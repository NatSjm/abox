# Homework 5: always-on agents on Temporal

| # | Task | Result |
|---|---|---|
| 1 | Reproduce the demo | ✅ the agent finds the broken app, investigates it on a request from the chat, and closes the issue after the fix; the reflection and reasoning jobs complete |

The stand ran in a GitHub Codespace with `make run`, twice: on 24 December, and on 25 December with
the [fixes](#what-went-wrong) from the first run. This branch, `lab-5`, is based on
`feat/temporal-demo`.

---

## The demo

### What I changed to run it in a fork

| Problem | Fix | Where |
|---|---|---|
| The spots (sub-agents) call Claude through the author's Anthropic organization. Without its ids the pod would not start | Spots run on Gemini; the Anthropic settings are used only for a `claude-*` model | [chart templates](../alwayson/chart/templates), [values.yaml](../alwayson/chart/values.yaml) |
| Flux follows the author's published package, so changes in a fork never reach the cluster | Flux reads this branch | [flux.tf](../bootstrap/flux.tf) |
| Chat, spots and the judge in ego share one Gemini quota | Self-correction and ego's online evaluation are off | [values.yaml](../alwayson/chart/values.yaml), [ego.yaml](../releases/ego.yaml) |

### First run, 24 December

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

### Second run, 25 December

A new cluster, with `demo-web` broken again. This time "RCA for demo-web" in the chat started the
investigation: the chat gave its id, `rca-req-87c8c3ae1c012d6c`, and then posted the result, the
image tag `nginx:no-such-tag` does not exist.

| Workflow | Started by | Result |
|---|---|---|
| `reflection-1225-072218` | the reflection loop, by its timer | Completed in 36 s |
| `rca-req-87c8c3ae1c012d6c` | a request in the chat | Completed in 2 min 22 s |
| `reasoning-1225-073218` | the reasoning loop, by its timer | Completed; the screenshot below was taken while it was running |

![Temporal: the investigation started from the chat is completed, no failures](screenshots/07-temporal-rca-from-chat.png)

`make demo-fix` then set a valid image tag. The agent saw the application become ready and closed
`iss-1` by itself. It also remembers the issue and its cause:

![Matrix: the issue is resolved, and what the agent remembers](screenshots/08-chat-fixed-and-memory.png)

### What went wrong

| Problem | Cause | Status |
|---|---|---|
| On "RCA for demo-web" the chat answered by itself and started no workflow | The small chat model did not call `start_rca`, and the system prompt did not mention that tool. I started the investigation through the API | Fixed: I added the tool and a rule for it to the [prompt](../alwayson/chart/files/chat-system-prompt.md), and in the second run the chat started the workflow |
| The reasoning spot failed: `429 ... free_tier_requests, limit: 20, model: gemini-3.8-flash` | A free key allows 20 requests a day to this model, and the first two jobs used them up | I set the model to `gemini-3.5-flash-lite` (500 requests a day), one spot at a time. In the second run the reasoning job completed |
| The chat said the issue was "first seen about 19 minutes ago", though the events had started 2 minutes before | A mistake of the model. In the second run too: "about 20 minutes ago" for an issue closed 2 minutes before | Left as it is |

![Matrix: the team room, where the chat answered without an investigation](screenshots/06-chat-team.png)
