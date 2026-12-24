# Homework 4: abox, AX and AX Studio

| # | Task | Result |
|---|---|---|
| 1 | Deploy abox, fix the agent's access to x-ray and the Kubernetes / GitHub MCP servers | ✅ works for the pod and for the AX Task |
| 2 | Get to know AX and AX Studio | ✅ `alwayson` runs as an AX Task |
| 3 | Run a sample sandbox, try what AX can do | ✅ suspend and resume, network limits |

The stand ran in a GitHub Codespace (4 cores, 16 GB) with `make run`. This branch, `lab-4`, is
based on `feat/ax-studio`. `alwayson` runs in the cluster twice: as a Deployment (the pod) and as
an AX Task in a sandbox of Agent Substrate.

![All releases are ready except ego](screenshots/01-helmreleases.png)

- [1. Access to x-ray, Kubernetes and GitHub](#1-access-to-x-ray-kubernetes-and-github)
- [2. AX and AX Studio](#2-ax-and-ax-studio)
- [3. Sample sandbox](#3-sample-sandbox)
- [Bugs found](#bugs-found)

---

## 1. Access to x-ray, Kubernetes and GitHub

### What was broken

| Problem | Cause | Fix | Where |
|---|---|---|---|
| No GitHub from the pod | The image has no root certificates: `x509: certificate signed by unknown authority` | The pod gets the host's CA bundle | [seed.sh](../scripts/seed.sh), [deployment.yaml](../alwayson/chart/templates/deployment.yaml) |
| No x-ray | The key was the placeholder `unset` | `make run` creates keys for the pod and the Task | [setup.sh](../scripts/setup.sh) |
| The Task had no x-ray even with a key | The agent connects only at its start, and only the pod was restarted | The Task is replaced too | [alwayson-xray.sh](../scripts/alwayson-xray.sh) |
| Every event dropped as noise | The chart named a service map that a new cluster does not have | The chart installs a map (taken from `feat/temporal-demo`) | [map.yaml](../alwayson/chart/templates/map.yaml), [values.yaml](../alwayson/chart/values.yaml) |

Kubernetes access needed no fix. I only limited the tools of its MCP server, because
`configuration_view` would show the model the kubeconfig with its token.

Flux reads this branch directly ([flux.tf](../bootstrap/flux.tf)). Upstream it reads a published
package, so changes made in a fork would never reach the cluster.

### How I checked it

| Source | Question in the chat | Answer |
|---|---|---|
| x-ray | What does `ax-server` call, and what calls it? | Found the service and its neighbours (see [Bugs found](#bugs-found)) |
| Kubernetes | Which pods run in the `xray` namespace? | One pod, `Running`, 2/2 ready |
| GitHub | Which branches does `triageagent-dev/alwayson` have? | `feat/avatar`, `feat/temporal-demo`, `main` |

The log of the AX Task shows that its copy of the agent connected to the same three servers:
`xray`, `k8s` and `gh`.

**x-ray**, the first answer has the edges reversed, the raw data below it is right:

![Chat: neighbours of ax-server from x-ray](screenshots/03-chat-xray.png)

**Kubernetes and GitHub**, with the service graph on the left:

![Chat: pods in the xray namespace and branches on GitHub](screenshots/04-chat-k8s-github.png)

### End-to-end check

```bash
kubectl create deployment demo-web --image=nginx:no-such-tag
```

1. The agent opened an issue for `demo-web`, starting as `critical`.
2. The decision model lowered it to `warning` (probability 0.64).
3. In the chat the agent named the cause, an image tag that does not exist, and suggested the
   `kubectl set image` command.

![Events: demo-web opened an issue, events of unknown services are dropped as noise](screenshots/05-events.png)

![Issue for demo-web, lowered from critical to warning](screenshots/06-demo-web-issue.png)

![Chat: what is wrong with demo-web and how to fix it](screenshots/07-chat-demo-web.png)

---

## 2. AX and AX Studio

- **[AX](https://github.com/google/ax)** runs each task in its own sandbox and can suspend and
  resume it.
- **[AX Studio](https://github.com/agentexecutor/studio)** is a web UI for it: tasks, logs, a
  terminal, and what each task may reach.

Studio shows `alwayson` as `Running`, with five hosts it may reach, among them the Kubernetes API,
the x-ray gateway, Gemini and GitHub. The keys for x-ray, Gemini and GitHub are added outside the
sandbox by the egress gateway; inside there are only placeholders. The Kubernetes token is inside
the sandbox, but it is read-only.

![AX Studio: alwayson is running as a task](screenshots/08-studio-tasks.png)

![AX Studio: the hosts alwayson may reach](screenshots/09-studio-alwayson-egress.png)

---

## 3. Sample sandbox

### State survives a suspend

```console
$ ax ssh simple-task -- sh -c 'echo hello > /workspace/test.txt'
$ ax suspend task simple-task
task.ax.io/simple-task suspended
$ ax get tasks
NAME          ATESPACE   STATE       ACTOR         AGE
simple-task   default    Suspended   simple-task   3m
alwayson      default    Running     alwayson      1h
$ ax resume task simple-task
task.ax.io/simple-task resumed
$ ax ssh simple-task -- cat /workspace/test.txt
hello
```

![Terminal: write a file, suspend, resume, read it back](screenshots/10-sandbox-suspend-resume.png)

### A task reaches only the hosts of its Gateway

[net-task.yaml](net-task.yaml) allows `github.com` and nothing else. From inside the sandbox:

```console
ALLOWED https://github.com/robots.txt
wget: bad address 'example.com'
BLOCKED https://example.com
```

![Terminal: github.com is allowed, example.com is blocked](screenshots/11-gateway-allowed-blocked.png)

![AX Studio: net-task may reach github.com only](screenshots/12-studio-net-task.png)

---

## Bugs found

| Bug | Details | Status |
|---|---|---|
| Reversed edges in the service graph | The agent says `ax-server` calls `alwayson`. The raw x-ray data says the opposite. The graph also shows duplicate nodes | Fixed in [my alwayson fork](https://github.com/NatSjm/alwayson/blob/lab-2/internal/xray/parse.go) in an earlier lab, but not in the published image used here |
| ego does not install | `feat/ax-studio` asks for chart 0.8.3, which is not in the registry (the oldest is 0.9.3) | Left as it is, not needed here. The other 10 releases are ready |
| The AX sample does not start | `examples/simple.yaml` of v0.4.0-rc.2 uses an image that cannot be pulled anonymously | Worked around with the public `alpine:3.21` image from the current sample |

The service graph: the header counts 27 services, but there are more nodes than that, because
neighbours appear a second time under their full names.

![Service graph with duplicate nodes](screenshots/02-service-graph.png)
