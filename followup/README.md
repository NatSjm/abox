# followup: "status in 5 minutes"

A Temporal workflow of this fork. In the chat of alwayson, write `status in 5 minutes`: five minutes
later the team room gets a message with the open issues and what changed since you asked.

A chat model answers now or not at all, so on its own it can only promise. Here Temporal keeps the
promise:

```mermaid
flowchart LR
    A[Chat: status in 5 minutes] -->|MCP tool schedule_status| B[Read the issues]
    B --> C{{Durable timer}}
    C -->|time is up| D[Read the issues again]
    C -->|signal cancel| F[End, write nothing]
    D --> E[Write what changed in the chat]
```

- The timer is in Temporal: a restart of this pod, of alwayson or of the chat does not lose it.
- No model is called. The message is built from the two readings, so nothing in it is invented.
- If alwayson does not answer, the message says so. If the chat is down, it is tried for 30 minutes.
- The same request twice in one minute is one promise.
- It has no access to Kubernetes: it reads issues and writes in the chat through alwayson's MCP
  endpoint, and only alwayson may reach its own tools.

| File | |
|---|---|
| [chart/files/workflow.py](chart/files/workflow.py) | `StatusLaterWorkflow` and the text of the message |
| [chart/files/service.py](chart/files/service.py) | the worker, its activities and the MCP tools |
| [chart/templates/followup.yaml](chart/templates/followup.yaml) | a stock Python image with the code from a ConfigMap: no image to build |
| [../releases/followup.yaml](../releases/followup.yaml) | the Flux release |

The tests run the workflow on a Temporal test server that skips time:

```bash
cd followup/tests && uv run --no-project --python 3.12 --with temporalio==1.38.0,pytest,pytest-asyncio pytest
```

Flux upgrades the chart only when the version in `chart/Chart.yaml` changes.
