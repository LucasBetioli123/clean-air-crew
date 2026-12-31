# clean-air-crew

A small multi-agent service that answers one question: **is it a good moment to be outside, in this place?**
It combines air quality and weather from public data. A local small language model writes the advice,
and the model also decides which specialist agents to ask.

![CI](https://github.com/LucasBetioli123/clean-air-crew/actions/workflows/ci.yml/badge.svg)

## Why this exists

Outdoor decisions (running, school trips, a walk with an asthmatic child) depend on numbers that people
rarely read together. Air quality, heat and UV each have published safety limits, but the answer is
usually spread across three apps. This project reads the numbers, decides the verdict with fixed rules,
and asks a language model to call the specialists and explain the result in plain words.

The design follows one rule: **safety decisions are plain code, the model only asks and writes.**
A model can be wrong, and a small one on a laptop is often wrong. So the verdict (`OK`, `CAUTION`,
`AVOID`, `UNKNOWN`) comes from thresholds in `rules.py`, and the model never sets it. Code also asks any
specialist the model skipped, and an `UNKNOWN` answer never gets model advice.

## Architecture

```mermaid
flowchart LR
    U[User / curl] -->|city and note| C[Coordinator agent<br/>CrewAI crew]
    C -->|A2A message| A[Air agent<br/>rules only]
    C -->|A2A message| W[Weather agent<br/>rules only]
    A -->|Open-Meteo air quality| API1[(Open-Meteo)]
    W -->|Open-Meteo forecast| API2[(Open-Meteo)]
    C -->|tool calls| M[Local Qwen3 1.7B<br/>Ollama, in the cluster]
    C -->|verdict from rules.py| V[Verdict]
    C -->|two sentences| M
    V --> C
    C -->|verdict + advice| U
```

- **Air and weather agents** are A2A servers. Each answers with one opinion (`OK`/`CAUTION`/`AVOID`/`UNKNOWN`)
  and its reason. They use no model.
- **Coordinator** is an A2A server whose executor runs a CrewAI crew:
  1. a *research* agent with one tool per specialist, which calls them over A2A;
  2. code consults any specialist the model did not call, so no check is skipped;
  3. code combines the opinions into the verdict (`rules.verdict`);
  4. an *advisor* agent writes two sentences of advice from the verdict and the readings.
  For `UNKNOWN` the advisor is not called: the fixed text is used.
- If the model is down, returns nothing, or returns a verdict label in its advice, the coordinator
  uses a fixed text for that verdict and says so in the answer (`advice_source: template`).

## What each technology does here

- **CrewAI** runs the coordinator's two small crews: agents with a role, tools and a task.
  The verdict does not depend on it; the model decides which specialists to ask and writes the advice.
- **A2A (Agent2Agent protocol)** lets each agent run as its own HTTP service with a public agent card
  (`/.well-known/agent-card.json`). The coordinator finds specialists by URL and sends them messages.
  It uses the official `a2a-sdk` 1.4.1.
- **Kubernetes** runs the agents and the Ollama model server as Deployments with probes, so a dead pod is
  restarted and a dead specialist is reported as `UNKNOWN`, never as `OK`. The model server is reachable
  only inside the cluster.

## Why these choices

- **No CrewAI A2A integration.** CrewAI's `a2a` extra pins `a2a-sdk~=0.3.10`, which conflicts with `a2a-sdk` 1.4.1
  (checked with `pip install --dry-run`). The A2A calls are made by our own client inside a CrewAI tool.
- **Local model, no API key.** Ollama serves `qwen3:1.7b`. It is the only model tested that called the
  specialist tools (see the results below), so it replaced the Qwen2.5 models used in the first version.
- **Rules, not the model, for thresholds:** US EPA AQI bands (caution at 101, avoid at 151), NWS heat-index
  bands (caution at 32 °C feels-like, avoid at 40 °C), WHO UV bands (caution at 8, avoid at 11), any rain is caution.
  Missing data never becomes `OK`.

## How to run

Local, no containers:

```bash
pip install -r requirements.txt
pytest -q
```

Run the agents (three terminals, or three processes):

```bash
clean-air serve air          # PORT=8001
clean-air serve weather      # PORT=8002
AGENT_URLS="air=http://localhost:8001,weather=http://localhost:8002" PORT=8000 clean-air serve coordinator
clean-air ask "Curitiba" --note "I run at 6am and have asthma"
```

The coordinator needs an OpenAI-compatible endpoint. With Ollama:

```bash
ollama pull qwen3:1.7b
LLM_MODEL=openai/qwen3:1.7b LLM_BASE_URL=http://localhost:11434/v1 clean-air serve coordinator
```

Kubernetes: see `k8s.yaml`. Build the image and load it into the cluster. The Ollama pod reads its models
from `/mnt/ollama-models` on the node, so put the pulled models there. The file creates the namespace, the
agents and the `ollama` Service (ClusterIP only).

## Measured results

Evaluation: `evaluation/run.py`. Eleven fixed cases with fixed readings (no live weather), real local models,
CPU only, Windows 10, 12 GB RAM. Raw output is in `results/` (not committed).

| Measure | qwen2.5:0.5b | qwen2.5:1.5b | qwen3:1.7b |
|---|---|---|---|
| Verdict matches the expected one (11 cases) | 11/11 | 11/11 | 11/11 |
| Specialist calls made by the model | 0 of 22 | 0 of 22 | 22 of 22 |
| Specialist calls made by code (fallback) | 22 | 22 | 0 |
| Structured tool calls from the model | 0 | 0 | 40 |
| Replies that wrote a tool name as text | 0 | 11 | 3 |
| Advice from the model (rest: fixed text) | 8/11 | 10/11 | 10/11 |
| Mean time per answer | 4.7 s | 5.3 s | 71.0 s |

Notes on the table:

- The Qwen2.5 columns were measured before the rule "UNKNOWN never asks the model for advice" was added.
  Their advice counts for the `air agent down` case may differ from that rule.
- The Qwen3 column was measured with that rule in place.

What these numbers say:

- **The verdict is right in all cases** because it comes from code. This row tests the rules, not the model.
- **Why the Qwen2.5 models never called the tools.** The tool schema is sent to Ollama in every case (checked
  with a trace of the request). Qwen2.5 wrote the call as JSON text in its reply instead of as a tool call,
  so CrewAI did not run it. A direct request with a short prompt did produce a tool call, so the difference
  is in how the model follows the long CrewAI prompt. Two approaches failed (explicit instruction, and
  CrewAI's text-based ReAct mode); the model was then replaced.
- **Qwen3 called the tools** in every specialist slot, so the research agent does the work it is meant to do.
  Code still consults any specialist the model skipped; this did not happen in these cases.
- **Advice acceptance is a format check, not a quality check.** The validator checks length and that no verdict
  label appears. It does not check facts. Reading the advice by hand (the set from before the UNKNOWN rule),
  most sentences match the readings, but several are generic. The `UNKNOWN` case had advice that recommended
  going outside; the rule now prevents that.
- **Latency is a real cost.** Qwen3 is in thinking mode and runs on CPU, so one answer takes about a minute
  and sometimes two. A GPU or a smaller model would be needed for a real service.

## Kubernetes run (k3s)

Run on k3s `v1.31.4` inside a privileged Docker container (`rancher/k3s:v1.31.4-k3s1`), one node,
with `clean-air-crew:1.0` imported into the cluster. Real Open-Meteo data, real A2A calls between pods.

The first run (before the model server was in the cluster) gave these results:

| Step | Result |
|---|---|
| Apply `k8s.yaml` (5 pods: air x2, weather x2, coordinator x1) | all Running and Ready |
| Ask Curitiba from inside the coordinator pod | `OK` (AQI 44, feels like 24 °C, UV 0, no rain) |
| Delete one `air` pod, ask 3 times right after | `OK` each time; the second air pod answered, and the replacement came up |
| Scale `air` to 0, ask | `UNKNOWN` with `[no answer from: air]`; other readings still shown |
| Scale `air` back to 2, ask | `OK` again |

Problems found while running and fixed in the repo:

- The pods crashed at start: the image had a read-only root filesystem and no writable `/tmp`
  (fixed with an `emptyDir` at `/tmp`), and CrewAI wrote to `/.local` under the home directory
  (fixed with `HOME=/tmp` in the Dockerfile).
- The pods could not reach Ollama on the host: it listens on `127.0.0.1`, and the cluster got
  `Connection refused`. The first run therefore used the fixed fallback text for every answer.

**Model inside the cluster.** The `ollama` Deployment and its ClusterIP Service run Qwen3 inside the
cluster, so the host's Ollama is not exposed. One answer from the coordinator pod, with the model in the
cluster:

- `advice_source: model`, both specialists consulted by the model, verdict `OK`, no error.
- Advice: "Stay hydrated to prevent dehydration and ensure proper breathing during exercise. Carry your
  inhaler and wear light clothing to avoid overheating and maintain comfort."

The kill-a-pod and scale-to-zero checks above were not repeated with the model in the cluster.
The memory on this PC was low during the run (about 0.4 GB free with the k3s container and the model
pod), so the model pod's 3 GB limit is not a tested sizing.

## Honest limits

- No authentication. Anyone who can reach the coordinator can ask it questions. Do not expose it to the internet as is.
- Not health advice. The thresholds are general public limits, not a medical assessment.
- Qwen3 calls the tools, but the advice is checked for form, not for truth. Several answers are generic.
  Read the advice before relying on it.
- Latency: about a minute per answer on CPU. Not suitable for interactive use without better hardware.
- The Ollama image is `latest`, not pinned. The Ollama container runs as root inside its own pod.
- Depends on Open-Meteo, a free public service with no uptime guarantee. A failed call becomes `UNKNOWN`.
- Only tested on one Windows machine with CPU inference, and on a local k3s cluster in a Docker container.
- The evaluation uses fixed readings, not live data, so it does not measure forecast accuracy.

## Layout

```
src/clean_air/rules.py     thresholds and verdict (no I/O)
src/clean_air/weather.py   Open-Meteo calls
src/clean_air/a2a.py       A2A servers and client
src/clean_air/crew.py      CrewAI crews, advice check, fallback text
src/clean_air/cli.py       serve / ask commands
tests/                     unit and A2A tests, no network, no model
evaluation/run.py          real-model evaluation
k8s.yaml                   namespace, agent and Ollama Deployments, Services, ConfigMap
```
