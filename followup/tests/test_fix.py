"""Run as followup/README.md says."""

import sys
from pathlib import Path

import pytest
from temporalio import activity
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

sys.path.insert(0, str(Path(__file__).parents[1] / "chart" / "files"))
from fix import ApprovedFixWorkflow, Change, Decision, FixRequest, parse_image, why_not  # noqa: E402

OLD, NEW = "nginx:no-such-tag", "nginx:1.27"


@pytest.mark.parametrize(
    ("image", "parsed"),
    [
        ("nginx:1.27", ("library/nginx", "1.27")),
        ("docker.io/bitnami/nginx:1", ("bitnami/nginx", "1")),
        ("ghcr.io/nginx:1", None),
        ("evil.example/a/nginx:1", None),
        ("localhost/nginx:1", None),
        ("nginx", None),
        ("nginx@sha256:00", None),
        ("nginx:1.27\n", None),
        ("../nginx:1", None),
    ],
)
def test_parse_image(image, parsed):
    assert parse_image(image) == parsed


def test_only_the_tag_may_change():
    assert why_not(OLD, NEW) == ""
    assert "already runs" in why_not(NEW, NEW)
    assert "only the tag" in why_not(OLD, "bitnami/nginx:1.27")
    assert "not name:tag" in why_not(OLD, "ghcr.io/nginx:1.27")


class Cluster:
    """demo-web, as far as the workflow can tell."""

    def __init__(self, tags=(NEW,), starts=(NEW,)):
        self.image, self.tags, self.starts = OLD, tags, starts
        self.said, self.changes = [], []

    def activities(self):
        @activity.defn(name="read_image")
        async def read_image(deployment: str) -> str:
            return self.image

        @activity.defn(name="tag_exists")
        async def tag_exists(image: str) -> bool:
            return image in self.tags

        @activity.defn(name="set_image")
        async def set_image(change: Change) -> None:
            if self.image != change.old:
                raise ApplicationError(f"the image is {self.image} now", non_retryable=True)
            self.image = change.new
            self.changes.append(change.new)

        @activity.defn(name="is_ready")
        async def is_ready(change: Change) -> bool:
            return self.image in self.starts

        @activity.defn(name="say")
        async def say(text: str) -> None:
            self.said.append(text)

        return [read_image, tag_exists, set_image, is_ready, say]


async def run(cluster, person=None, image=NEW):
    async with await WorkflowEnvironment.start_time_skipping() as env:
        async with Worker(env.client, task_queue="t", workflows=[ApprovedFixWorkflow], activities=cluster.activities()):
            handle = await env.client.start_workflow(
                ApprovedFixWorkflow.run, FixRequest("demo-web", image), id="fix-1", task_queue="t"
            )
            if person:
                while (await handle.query(ApprovedFixWorkflow.state)).phase != "waiting":
                    await env.sleep(0.1)
                assert cluster.changes == [], "changed before a decision"
                await person(handle)
            return await handle.result()


async def approve(handle):
    await handle.signal(ApprovedFixWorkflow.decide, Decision(True))


async def reject(handle):
    await handle.signal(ApprovedFixWorkflow.decide, Decision(False))


async def test_approved():
    c = Cluster()
    assert (await run(c, approve)).phase == "fixed"
    assert c.changes == [NEW]
    assert "make fix-approve ID=fix-1" in c.said[0] and "Nothing is changed yet" in c.said[0]
    assert "is ready" in c.said[1]


async def test_rejected():
    c = Cluster()
    assert (await run(c, reject)).phase == "rejected"
    assert c.changes == []


async def test_the_first_decision_counts():
    async def reject_then_approve(handle):
        await reject(handle)
        try:
            await approve(handle)
        except Exception:  # already over
            pass

    c = Cluster()
    assert (await run(c, reject_then_approve)).phase == "rejected"
    assert c.changes == []


async def test_no_answer():
    c = Cluster()
    assert (await run(c)).phase == "expired"
    assert c.changes == []


async def test_not_ready_is_rolled_back():
    c = Cluster(starts=())
    assert (await run(c, approve)).phase == "rolled back"
    assert c.changes == [NEW, OLD]
    assert f"I put {OLD} back" in c.said[-1]


async def test_somebody_else_changed_it():
    async def change_and_approve(handle):
        c.image = "nginx:1.26"
        await approve(handle)

    c = Cluster()
    assert (await run(c, change_and_approve)).phase == "not applied"
    assert c.image == "nginx:1.26"


@pytest.mark.parametrize("image", ["nginx:9.99", "redis:7", "ghcr.io/x/nginx:1", OLD])
async def test_refused_without_asking(image):
    c = Cluster()
    end = await run(c, image=image)
    assert end.phase == "refused" and end.note
    assert (c.said, c.changes) == ([], [])
