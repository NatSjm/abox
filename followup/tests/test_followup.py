"""Run as followup/README.md says."""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from temporalio import activity
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

sys.path.insert(0, str(Path(__file__).parents[1] / "chart" / "files"))
from workflow import Issue, StatusLaterWorkflow, StatusRequest, report  # noqa: E402

ASKED = datetime(2026, 12, 25, 7, 30, tzinfo=timezone.utc)
OPEN = Issue("iss-1", "demo-web", "warning", "open", "2026-12-25T07:29:10Z")
CLOSED = Issue("iss-1", "demo-web", "warning", "closed", "2026-12-25T07:29:10Z", "2026-12-25T07:33:45Z")
NEW = Issue("iss-2", "shop", "critical", "open", "2026-12-25T07:34:00Z")
REQ = StatusRequest(5)


def test_report_closed_and_new():
    assert report(REQ, ASKED, [OPEN], [CLOSED, NEW]) == (
        "Status, 5 min after you asked at 07:30 UTC: 1 open issue.\n"
        "- iss-2 shop: new, critical, last seen 07:34 UTC\n"
        "- iss-1 demo-web: closed at 07:33 UTC"
    )


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ([OPEN], [OPEN], "still open"),
        ([], [], "no open issues.\nNothing changed."),
        ([CLOSED], [CLOSED], "no open issues.\nNothing changed."),
        ([OPEN], [], "no longer listed, alwayson may have restarted"),
        (None, [OPEN], "I cannot say what changed"),
        ([OPEN], None, "unknown. I could not read the issues"),
    ],
)
def test_report_cases(before, after, expected):
    assert expected in report(REQ, ASKED, before, after)


async def run(looks, script, say_failures=0):
    """Run the workflow with fake activities on a Temporal server that skips time."""
    looks, said, failures = list(looks), [], [say_failures]

    @activity.defn(name="look")
    async def look(service: str) -> list[Issue]:
        found = looks[0] if len(looks) == 1 else looks.pop(0)
        if found is None:
            raise ApplicationError("alwayson is down")
        return found

    @activity.defn(name="say")
    async def say(text: str) -> None:
        if failures[0]:
            failures[0] -= 1
            raise ApplicationError("chat is down")
        said.append(text)

    async with await WorkflowEnvironment.start_time_skipping() as env:
        async with Worker(env.client, task_queue="t", workflows=[StatusLaterWorkflow], activities=[look, say]):
            handle = await env.client.start_workflow(StatusLaterWorkflow.run, REQ, id="w", task_queue="t")
            result = await script(env, handle)
            # The server's clock runs on after the workflow, so take the workflow's own times.
            ran = await handle.describe()
            return result, said, ran.close_time - ran.start_time


async def wait(env, handle):
    return await handle.result()


async def test_waits_then_reports_the_change():
    result, said, took = await run([[OPEN], [CLOSED]], wait)
    assert said == [result]
    assert "iss-1 demo-web: closed at 07:33 UTC" in result
    assert timedelta(minutes=5) <= took < timedelta(minutes=6)


async def test_chat_down_for_a_while():
    _, said, _ = await run([[OPEN]], wait, say_failures=4)
    assert len(said) == 1


async def test_agent_down_says_so():
    _, said, _ = await run([None], wait)
    assert "unknown" in said[0]


async def test_cancel_writes_nothing():
    async def cancel(env, handle):
        await env.sleep(60)
        assert (await handle.query(StatusLaterWorkflow.state)).phase == "waiting"
        await handle.signal(StatusLaterWorkflow.cancel)
        return await handle.result()

    result, said, took = await run([[OPEN]], cancel)
    assert (result, said) == ("cancelled", [])
    assert took < timedelta(minutes=5)
