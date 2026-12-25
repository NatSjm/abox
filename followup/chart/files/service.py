"""The followup service: a Temporal worker and the MCP tools that start its workflows.

alwayson connects to the tools (--mcp-server=followup=...), so its chat can call
them. The worker reads issues and writes in the chat through alwayson's own MCP
endpoint. In Kubernetes it may change one deployment, after a person approved it.
There is no tool to approve: a model must not answer its own proposal.
"""

import asyncio
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

import uvicorn
from mcp import Client as MCPClient
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from starlette.responses import Response
from temporalio import activity
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError
from temporalio.worker import Worker

from cluster import is_ready, read_image, set_image, tag_exists
from fix import ApprovedFixWorkflow, FixRequest
from workflow import MAX_MINUTES, TASK_QUEUE, Issue, StatusLaterWorkflow, StatusRequest

TEMPORAL = os.environ.get("TEMPORAL_ADDRESS", "temporal.temporal.svc.cluster.local:7233")
ALWAYSON = os.environ.get("ALWAYSON_MCP_URL", "http://alwayson.alwayson.svc.cluster.local:8090/mcp")
FIX_DEPLOYMENT = os.environ.get("FIX_DEPLOYMENT", "demo-web")
PORT = int(os.environ.get("PORT", "8080"))

log = logging.getLogger("followup")


async def ask_alwayson(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    async with MCPClient(ALWAYSON, read_timeout_seconds=15) as client:
        result = await client.call_tool(tool, args)
    if result.is_error:
        raise RuntimeError(f"{tool}: " + " ".join(getattr(c, "text", "") for c in result.content))
    return result.structured_content or {}


@activity.defn
async def look(service: str) -> list[Issue]:
    args: dict[str, Any] = {"status": ["any"], "limit": 200}
    if service:
        args["service"] = [service]
    out = await ask_alwayson("get_issues", args)
    return [
        Issue(
            id=i.get("issue_id", ""),
            service=i.get("service", ""),
            severity=i.get("severity", ""),
            status=i.get("status", "open"),
            last_seen=i.get("last_seen", ""),
            closed_at=i.get("closed_at", ""),
        )
        for i in out.get("issues") or []
    ]


@activity.defn
async def say(text: str) -> None:
    await ask_alwayson("post_to_room", {"text": text})


def tools(temporal: Client) -> MCPServer:
    mcp = MCPServer("followup", version="0.1.0")

    @mcp.tool()
    async def schedule_status(
        minutes: Annotated[int, Field(ge=1, le=MAX_MINUTES, description="how many minutes from now")],
        service: Annotated[str, Field(description="exact service name; empty for all services")] = "",
    ) -> dict[str, str]:
        """Promise a status report later: after the given minutes a message with the open issues,
        and what changed since now, is written in the team chat. Use it for "status in 5 minutes",
        "check again in an hour", "remind me later how it is". Returns the id and the time it is due."""
        now = datetime.now(timezone.utc)
        slug = re.sub(r"[^a-z0-9]+", "-", service.lower()).strip("-")
        # The same request twice in a minute is one promise, not two.
        wid = "-".join(filter(None, ["status", f"{now:%m%d-%H%M}", f"{minutes}m", slug]))
        try:
            handle = await temporal.start_workflow(
                StatusLaterWorkflow.run,
                StatusRequest(minutes=minutes, service=service),
                id=wid,
                task_queue=TASK_QUEUE,
                id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
                rpc_timeout=timedelta(seconds=10),
            )
            started = (await handle.describe()).start_time
        except RPCError as err:
            raise ToolError(f"not scheduled, Temporal did not accept it: {err}") from err
        due = datetime.fromtimestamp(started.timestamp() + minutes * 60, timezone.utc)
        return {"id": wid, "due": f"{due:%H:%M UTC}"}

    @mcp.tool()
    async def list_scheduled() -> dict[str, list[dict[str, str]]]:
        """The status reports that are promised and not yet written."""
        out = []
        async for w in temporal.list_workflows("WorkflowType='StatusLaterWorkflow' AND ExecutionStatus='Running'"):
            state = await temporal.get_workflow_handle_for(StatusLaterWorkflow.run, w.id).query(StatusLaterWorkflow.state)
            out.append({"id": w.id, "phase": state.phase, "due": state.due})
        return {"scheduled": out}

    @mcp.tool()
    async def cancel_status(id: Annotated[str, Field(description="id that schedule_status returned")]) -> dict[str, str]:
        """Cancel a promised status report by its id."""
        handle = temporal.get_workflow_handle_for(StatusLaterWorkflow.run, id)
        try:
            found = await handle.describe()
        except RPCError as err:
            raise ToolError(f"no status report {id}: {err}") from err
        if found.workflow_type != "StatusLaterWorkflow" or found.status != WorkflowExecutionStatus.RUNNING:
            raise ToolError(f"{id} is not a status report that is still waiting")
        await handle.signal(StatusLaterWorkflow.cancel)
        return {"id": id, "state": "cancelled"}

    @mcp.tool()
    async def propose_fix(
        image: Annotated[str, Field(description="the image to run, name:tag; only the tag may differ from the current one")],
        deployment: Annotated[str, Field(description="the deployment to fix")] = FIX_DEPLOYMENT,
    ) -> dict[str, str]:
        """Propose to change the image of a deployment. The proposal is written in the team chat and
        waits for a person, who approves or rejects it with a command. You cannot approve it, and
        nothing changes before that. Returns the id of the proposal, or why it was refused."""
        if deployment != FIX_DEPLOYMENT:
            raise ToolError(f"not proposed: I may only change {FIX_DEPLOYMENT}")
        wid = f"fix-{deployment}-{datetime.now(timezone.utc):%m%d-%H%M%S}"
        waiting = "WorkflowType='ApprovedFixWorkflow' AND ExecutionStatus='Running'"
        try:
            async for w in temporal.list_workflows(waiting):
                raise ToolError(f"not proposed: {w.id} is still open, a person has to answer it first")
            handle = await temporal.start_workflow(
                ApprovedFixWorkflow.run,
                FixRequest(deployment=deployment, image=image),
                id=wid,
                # An id is one proposal: a late approval must not meet another one.
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                task_queue=TASK_QUEUE,
                rpc_timeout=timedelta(seconds=10),
            )
            for _ in range(20):
                state = await handle.query(ApprovedFixWorkflow.state)
                if state.phase != "checking":
                    break
                await asyncio.sleep(1)
        except WorkflowAlreadyStartedError as err:
            raise ToolError(f"not proposed: {wid} exists already, try again") from err
        except RPCError as err:
            raise ToolError(f"not proposed, Temporal did not accept it: {err}") from err
        if state.phase == "refused":
            raise ToolError(f"not proposed: {state.note}")
        return {"id": wid, "state": state.phase, "change": f"{state.old} -> {image}"}

    @mcp.tool()
    async def get_fix(id: Annotated[str, Field(description="id that propose_fix returned")]) -> dict[str, str]:
        """Where a proposed fix is: waiting for a person, fixed, rolled back, rejected or expired."""
        try:
            state = await temporal.get_workflow_handle_for(ApprovedFixWorkflow.run, id).query(ApprovedFixWorkflow.state)
        except RPCError as err:
            raise ToolError(f"no proposed fix {id}: {err}") from err
        return {"id": id, "state": state.phase, "note": state.note}

    return mcp


def web(mcp: MCPServer):
    """The MCP endpoint, without sessions: alwayson connects once, at its start, and must
    keep its tools when this pod restarts. So GET, the stream of a session, is refused."""
    app = mcp.streamable_http_app(
        stateless_http=True,
        json_response=True,
        # Reached by a Service name, and by nothing outside the cluster.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    async def without_streams(scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET":
            await Response(status_code=405, headers={"Allow": "POST"})(scope, receive, send)
        else:
            await app(scope, receive, send)

    return without_streams


async def connect() -> Client:
    while True:
        try:
            return await Client.connect(TEMPORAL)
        except (RPCError, RuntimeError) as err:
            log.warning("Temporal at %s is not ready: %s", TEMPORAL, err)
            await asyncio.sleep(3)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    temporal = await connect()
    server = uvicorn.Server(uvicorn.Config(web(tools(temporal)), host="0.0.0.0", port=PORT, log_level="warning"))
    async with Worker(
        temporal,
        task_queue=TASK_QUEUE,
        workflows=[StatusLaterWorkflow, ApprovedFixWorkflow],
        activities=[look, say, read_image, tag_exists, set_image, is_ready],
    ):
        log.info("worker started on %s, tools on :%d/mcp", TEMPORAL, PORT)
        await server.serve()


if __name__ == "__main__":
    asyncio.run(main())
