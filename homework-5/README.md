# Homework 5: always-on agents on Temporal

| # | Task | Result |
|---|---|---|
| 1 | Reproduce the demo | ✅ investigation and reflection work; ⚠️ reasoning started and hit the daily limit of a free Gemini key |
| 2 | MAX: any Temporal workflow or "status in 5 minutes" | ⏳ not done yet, see [the plan](#2-max-status-in-5-minutes) |
| 3 | Choose the workflow that fits my tasks | ✅ [a fix that waits for a person's approval](#3-the-workflow-i-chose) |

The stand ran in a GitHub Codespace with `make run`. This branch, `lab-5`, is based on
`feat/temporal-demo`.

---

## 1. The demo

### What I changed to run it in a fork

| Problem | Fix | Where |
|---|---|---|
| The spots (sub-agents) call Claude through the author's Anthropic organization. Without its ids the pod would not start | Spots run on Gemini; the Anthropic settings are used only for a `claude-*` model | [chart templates](../alwayson/chart/templates), [values.yaml](../alwayson/chart/values.yaml) |
| Flux follows the author's published package, so changes in a fork never reach the cluster | Flux reads this branch | [flux.tf](../bootstrap/flux.tf) |
| Chat, spots and the judge in ego share one Gemini quota | Self-correction and ego's online evaluation are off | [values.yaml](../alwayson/chart/values.yaml), [ego.yaml](../releases/ego.yaml) |

### What happened

`make demo` deploys `demo-web` with an image tag that does not exist. The agent opened the issue
`iss-1`, and the work went on in Temporal:

| Workflow | Started by | Result |
|---|---|---|
| `rca-auto-default-deployment-demo-web` | a request to the agent's API | Completed in 3 min 5 s |
| `reflection-1224-205424` | the reflection loop, by its timer | Completed |
| `reasoning-1224-210424` | the reasoning loop, by its timer | The spot hit the Gemini limit, see [below](#what-went-wrong) |

![Temporal: two loops, a finished investigation and a running reflection](screenshots/01-temporal-workflows.png)

The investigation in Temporal: the leader starts a spot, follows its progress, reads the answer,
saves it to memory and removes the spot.

![Temporal: timeline of the investigation](screenshots/02-rca-timeline.png)

The spot is a task in its own sandbox. It may reach only five hosts, and its keys are added outside
the sandbox:

![AX Studio: the spot of the investigation](screenshots/03-ax-studio-rca-task.png)

The leader and the spots talk in Matrix rooms. The investigation spot found the cause, the tag
`nginx:no-such-tag`:

![Matrix: the leader's task and the spot's answer](screenshots/04-chat-investigation-spot.png)

![Matrix: the reflection spot](screenshots/05-chat-reflection-spot.png)

### What went wrong

| Problem | Cause | Status |
|---|---|---|
| On "RCA for demo-web" the chat answered by itself and started no workflow | The small chat model did not call `start_rca`, and the system prompt did not mention that tool. I started the investigation through the API | [Prompt](../alwayson/chart/files/chat-system-prompt.md) changed, not tested on the stand yet |
| The reasoning spot failed: `429 ... free_tier_requests, limit: 20, model: gemini-3.8-flash` | A free key allows 20 requests a day to this model, and the first two jobs used them up | Moved to `gemini-3.5-flash-lite`, one spot at a time; not tested yet |
| The chat said the issue was "first seen about 19 minutes ago", though the events had started 2 minutes before | A mistake of the model: its next answer gives the right time | Left as it is |

![Matrix: the team room, where the chat answered without an investigation](screenshots/06-chat-team.png)

---

## 2. MAX: "status in 5 minutes"

Not done yet. The agent has no tool for delayed work, so it cannot keep such a promise. The plan:

1. A chat tool, `schedule_status`, starts a workflow and answers with its id and time.
2. The workflow sleeps on a durable timer, so a restart of the agent does not lose it.
3. A minute before the time it collects fresh data: open issues, events, state of the applications.
4. On time it writes the status to the chat and a note to memory. If the model does not answer, it
   sends the plain data instead.

---

## 3. The workflow I chose

**A fix that waits for a person's approval.** In the demo the agent finds the cause and stops: its
access to the cluster is read-only, and a person runs the fix by hand. This workflow closes that gap
and still leaves the decision to a person.

```mermaid
flowchart TD
    A[RCA found the cause] --> B[Propose a fix:<br/>nginx:no-such-tag → nginx:1.27]
    B --> C{Does the tag exist<br/>in the registry?}
    C -- no --> B
    C -- yes --> D[Ask in the chat]
    D --> E{Wait for an answer}
    E -- rejected, or 30 min passed --> F[Change nothing, tell the team]
    E -- approved --> G[Apply the fix]
    G --> H{Is the application Ready<br/>within 2 min?}
    H -- yes --> I[Close the issue, save to memory]
    H -- no --> J[Roll back, tell the team]
```

| What it needs | What Temporal gives |
|---|---|
| Wait for a person for minutes or hours | A signal together with a durable timer |
| Survive a restart of the agent while waiting | State is kept in Temporal, not in the pod |
| Undo a fix that did not help | Compensation, the saga pattern |
| Know who approved what | The event history of the workflow |

Why not the others:

- **RCA and watch** is already in the demo, and it only observes.
- **Polling**, for example for new versions of an image, is useful but simpler: a schedule is enough.
