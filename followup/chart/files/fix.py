"""ApprovedFixWorkflow: change the image of a deployment, but only after a person says yes.

The agent finds the cause of a failure and may propose a fix; it cannot apply or
approve one. The workflow checks the proposal, asks in the team chat and waits
on a signal and a durable timer. No answer means no change. After a yes it
changes the image, watches the rollout and puts the old image back if the
deployment does not become ready.
"""

import re
from dataclasses import dataclass
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

DECIDE_WITHIN = timedelta(minutes=30)
READY_WITHIN = timedelta(minutes=2)
CHECK_EVERY = timedelta(seconds=5)

# name:tag on Docker Hub: no other registry and no digest.
_IMAGE = re.compile(r"(?:docker\.io/)?((?:[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*):([A-Za-z0-9_][A-Za-z0-9_.-]{0,127})")


def parse_image(image: str) -> tuple[str, str] | None:
    """nginx:1.27 as ("library/nginx", "1.27"); None if it is not a Docker Hub tag."""
    match = _IMAGE.fullmatch(image)
    if not match:
        return None
    name, tag = match.groups()
    owner, _, repository = name.rpartition("/")
    if "." in owner or owner == "localhost":
        return None  # a registry, not an owner
    return f"{owner or 'library'}/{repository}", tag


@dataclass
class FixRequest:
    deployment: str
    image: str


@dataclass
class Change:
    deployment: str
    old: str
    new: str


@dataclass
class Decision:
    approve: bool


@dataclass
class FixState:
    # checking, refused, waiting, applying, rolling back, and the ends:
    # fixed, rolled back, rejected, expired, not applied, stuck
    phase: str = "checking"
    note: str = ""
    old: str = ""
    new: str = ""


def why_not(old: str, new: str) -> str:
    """Why this change may not even be proposed; empty if it may."""
    if old == new:
        return f"it already runs {new}"
    wanted = parse_image(new)
    if wanted is None:
        return f"{new} is not name:tag on Docker Hub"
    current = parse_image(old)
    if current is None or current[0] != wanted[0]:
        return f"only the tag may change, and {new} is not the same image as {old}"
    return ""


def cause(err: ActivityError) -> str:
    return str(err.cause or err)


@workflow.defn
class ApprovedFixWorkflow:
    def __init__(self) -> None:
        self._state = FixState()
        self._decision: Decision | None = None

    @workflow.run
    async def run(self, req: FixRequest) -> FixState:
        me = workflow.info().workflow_id
        try:
            old = await self._do("read_image", req.deployment, str)
            refused = why_not(old, req.image)
            if not refused and not await self._do("tag_exists", req.image, bool):
                refused = f"{req.image} does not exist on Docker Hub"
        except ActivityError as err:
            old, refused = "", f"I could not check it: {cause(err)}"
        self._state.old, self._state.new = old, req.image
        if refused:
            return self._end("refused", refused)

        change = Change(req.deployment, old, req.image)
        minutes = int(DECIDE_WITHIN.total_seconds() // 60)
        await self._say(
            f"Proposed fix for {req.deployment}: {old} -> {req.image}. Nothing is changed yet.\n"
            "A person answers in a terminal, not here:\n"
            f"make fix-approve ID={me}\n"
            f"make fix-reject ID={me}\n"
            f"Without an answer in {minutes} min nothing changes."
        )
        # From here on a decision counts: people can have read the proposal.
        self._state.phase = "waiting"
        try:
            await workflow.wait_condition(lambda: self._decision is not None, timeout=DECIDE_WITHIN)
        except TimeoutError:
            return await self._tell("expired", f"{me}: nobody answered in {minutes} min. Nothing was changed.")
        if self._decision is None or not self._decision.approve:
            return await self._tell("rejected", f"{me}: rejected. Nothing was changed.")

        self._state.phase = "applying"
        try:
            await self._do("set_image", change)
        except ActivityError as err:
            return await self._tell("not applied", f"{me}: approved, but not applied: {cause(err)}")
        if await self._becomes_ready(change):
            return await self._tell("fixed", f"{me}: approved and applied. {req.deployment} runs {req.image} and is ready.")

        self._state.phase = "rolling back"
        waited = int(READY_WITHIN.total_seconds() // 60)
        try:
            await self._do("set_image", Change(req.deployment, req.image, old))
        except ActivityError as err:
            return await self._tell(
                "stuck",
                f"{me}: {req.deployment} was not ready {waited} min after the change to {req.image}, "
                f"and I could not put {old} back: {cause(err)}. A person has to look.",
            )
        return await self._tell(
            "rolled back", f"{me}: {req.deployment} was not ready {waited} min after the change to {req.image}. I put {old} back."
        )

    async def _becomes_ready(self, change: Change) -> bool:
        deadline = workflow.now() + READY_WITHIN
        while True:
            try:
                if await self._do("is_ready", change, bool, timedelta(seconds=20)):
                    return True
            except ActivityError:
                pass  # not known to be ready
            if workflow.now() >= deadline:
                return False
            await workflow.sleep(CHECK_EVERY)

    async def _do(self, name: str, arg, result: type | None = None, patience: timedelta = timedelta(minutes=2)):
        return await workflow.execute_activity(
            name,
            arg,
            result_type=result,
            start_to_close_timeout=timedelta(seconds=15),
            schedule_to_close_timeout=patience,
            retry_policy=RetryPolicy(maximum_interval=timedelta(seconds=10)),
        )

    async def _say(self, text: str) -> None:
        await workflow.execute_activity(
            "say",
            text,
            start_to_close_timeout=timedelta(seconds=30),
            schedule_to_close_timeout=timedelta(minutes=30),
            retry_policy=RetryPolicy(maximum_interval=timedelta(seconds=30)),
        )

    def _end(self, phase: str, note: str) -> FixState:
        self._state.phase, self._state.note = phase, note
        return self._state

    async def _tell(self, phase: str, text: str) -> FixState:
        self._end(phase, text)
        await self._say(text)
        return self._state

    @workflow.signal
    def decide(self, decision: Decision) -> None:
        if self._state.phase == "waiting" and self._decision is None:
            self._decision = decision

    @workflow.query
    def state(self) -> FixState:
        return self._state
