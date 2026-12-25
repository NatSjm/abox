# followup: two Temporal workflows of this fork

A service next to alwayson. Its chat starts the workflows through MCP tools, and they answer in the
team room.

## Status in 5 minutes

Write `status in 5 minutes` in the chat: five minutes later the team room gets a message with the
open issues and what changed since you asked. A chat model answers now or not at all, so on its own
it can only promise. Here Temporal keeps the promise:

```mermaid
flowchart LR
    A[Chat: status in 5 minutes] -->|MCP tool schedule_status| B[Read the issues]
    B --> C{{Durable timer}}
    C -->|time is up| D[Read the issues again]
    C -->|signal cancel| F[End, write nothing]
    D --> E[Write what changed in the chat]
```

- No model is called. The message is built from the two readings, so nothing in it is invented.
- If alwayson does not answer, the message says so. If the chat is down, it is tried for 30 minutes.
- The same request twice in one minute is one promise.

## A fix that a person approves

Write `propose a fix for demo-web` in the chat. The agent proposes an image, and a person decides:

```mermaid
flowchart TD
    A[Chat: propose a fix] -->|MCP tool propose_fix| B{Same image, and<br/>the tag exists?}
    B -- no --> R[Refuse, tell the chat why]
    B -- yes --> C[Ask in the team room]
    C --> D{{Signal, or a durable timer of 30 min}}
    D -- rejected, or no answer --> E[Change nothing]
    D -- approved --> F[Change the image]
    F --> G{Ready within 2 min?}
    G -- yes --> H[Tell the team; alwayson closes the issue]
    G -- no --> I[Put the old image back, tell the team]
```

```bash
make fix-approve ID=fix-demo-web-1225-084641    # the id is in the message
make fix-reject  ID=fix-demo-web-1225-084641
```

- There is no tool to approve: a model must not answer its own proposal. The decision is a signal,
  and it stays in the history of the workflow.
- If somebody changed the image while the proposal waited, nothing is applied.
- The pod may read and patch one deployment, `demo-web` (`fix` in [values.yaml](chart/values.yaml)),
  and nothing else in the cluster.

## How it is made

The timers and decisions are in Temporal: a restart of this pod, of alwayson or of the chat does not
lose them. Only alwayson may reach the tools (a NetworkPolicy).

| File | |
|---|---|
| [chart/files/workflow.py](chart/files/workflow.py) | `StatusLaterWorkflow` and the text of its message |
| [chart/files/fix.py](chart/files/fix.py) | `ApprovedFixWorkflow` |
| [chart/files/cluster.py](chart/files/cluster.py) | its activities: the deployment, and tags on Docker Hub |
| [chart/files/service.py](chart/files/service.py) | the worker, the chat's activities and the MCP tools |
| [chart/templates/followup.yaml](chart/templates/followup.yaml) | a stock Python image with the code from a ConfigMap: no image to build |
| [../releases/followup.yaml](../releases/followup.yaml) | the Flux release |

The tests run the workflows on a Temporal test server that skips time:

```bash
cd followup/tests && uv run --no-project --python 3.12 --with temporalio==1.38.0,pytest,pytest-asyncio pytest
```

Flux upgrades the chart only when the version in `chart/Chart.yaml` changes. alwayson reads the list of
tools once, at its start: after a change of the tools run `kubectl -n alwayson rollout restart deploy/alwayson`.
