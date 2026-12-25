"""StatusLaterWorkflow: "give me the status in N minutes", kept as a promise.

A chat model cannot wait: it answers now or not at all. Here Temporal waits. The
workflow looks at the issues when it is asked, sleeps on a durable timer, looks
again and writes in the team chat what changed. No model is called, so the
message cannot be invented, and a restart of any pod does not lose the timer.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

TASK_QUEUE = "followup"
MAX_MINUTES = 24 * 60


@dataclass
class StatusRequest:
    minutes: int
    service: str = ""  # empty: every service


@dataclass
class Issue:
    id: str
    service: str = ""
    severity: str = ""
    status: str = "open"
    last_seen: str = ""
    closed_at: str = ""


@dataclass
class State:
    phase: str = "starting"  # starting, waiting, reporting, done, cancelled
    due: str = ""
    before: list[Issue] = field(default_factory=list)


def _clock(value: str) -> str:
    """An RFC3339 time as "07:36 UTC"; anything else as it came."""
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc).strftime("%H:%M UTC")
    except ValueError:
        return value


def _line(issue: Issue, was: str) -> str:
    text = f"- {issue.id} {issue.service or 'unknown service'}: {was}"
    if issue.status == "closed":
        return text + (f" at {_clock(issue.closed_at)}" if issue.closed_at else "")
    if issue.severity:
        text += f", {issue.severity}"
    if issue.last_seen:
        text += f", last seen {_clock(issue.last_seen)}"
    return text


def report(req: StatusRequest, asked: datetime, before: list[Issue] | None, after: list[Issue] | None) -> str:
    """The chat message. None means that the agent did not answer."""
    about = f" of {req.service}" if req.service else ""
    head = f"Status{about}, {req.minutes} min after you asked at {asked.astimezone(timezone.utc):%H:%M UTC}: "
    if after is None:
        return head + "unknown. I could not read the issues from alwayson."

    still_open = [i for i in after if i.status != "closed"]
    lines = []
    if before is None:
        lines += [_line(i, "open") for i in still_open]
        lines.append("I could not read the issues when you asked, so I cannot say what changed.")
    else:
        was_open = {i.id for i in before if i.status != "closed"}
        lines += [_line(i, "still open" if i.id in was_open else "new") for i in still_open]
        lines += [_line(i, "closed") for i in after if i.status == "closed" and i.id in was_open]
        # Issues are in the agent's memory: a restart forgets them.
        gone = sorted(was_open - {i.id for i in after})
        if gone:
            lines.append(f"- {', '.join(gone)}: no longer listed, alwayson may have restarted")
        if not lines:
            lines.append("Nothing changed.")
    count = f"{len(still_open)} open issue{'' if len(still_open) == 1 else 's'}." if still_open else "no open issues."
    return "\n".join([head + count, *lines])


@workflow.defn
class StatusLaterWorkflow:
    def __init__(self) -> None:
        self._state = State()
        self._cancelled = False

    @workflow.run
    async def run(self, req: StatusRequest) -> str:
        asked = workflow.info().start_time
        due = asked + timedelta(minutes=req.minutes)
        self._state.due = due.isoformat()

        before = await self._look(req, timedelta(seconds=30))
        self._state.before = before or []

        self._state.phase = "waiting"
        left = max(due - workflow.now(), timedelta(0))
        try:
            await workflow.wait_condition(lambda: self._cancelled, timeout=left)
            self._state.phase = "cancelled"
            return "cancelled"
        except TimeoutError:
            pass

        self._state.phase = "reporting"
        after = await self._look(req, timedelta(minutes=2))
        text = report(req, asked, before, after)
        # The promise: keep trying while the agent or the chat restarts.
        await workflow.execute_activity(
            "say",
            text,
            start_to_close_timeout=timedelta(seconds=30),
            schedule_to_close_timeout=timedelta(minutes=30),
            retry_policy=RetryPolicy(maximum_interval=timedelta(seconds=30)),
        )
        self._state.phase = "done"
        return text

    async def _look(self, req: StatusRequest, patience: timedelta) -> list[Issue] | None:
        try:
            return await workflow.execute_activity(
                "look",
                req.service,
                result_type=list[Issue],
                start_to_close_timeout=timedelta(seconds=20),
                schedule_to_close_timeout=patience,
                retry_policy=RetryPolicy(maximum_interval=timedelta(seconds=10)),
            )
        except ActivityError:
            return None

    @workflow.signal
    def cancel(self) -> None:
        self._cancelled = True

    @workflow.query
    def state(self) -> State:
        return self._state
