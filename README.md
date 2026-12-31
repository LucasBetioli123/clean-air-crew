# clean-air-crew

A small multi-agent service that answers one question: **is it a good moment to be outside, in this place?**
It combines air quality and weather from public data, and a local small language model writes the advice.

![CI](https://github.com/LucasBetioli123/clean-air-crew/actions/workflows/ci.yml/badge.svg)

## Why this exists

Outdoor decisions (running, school trips, a walk with an asthmatic child) depend on numbers that people
rarely read together. Air quality, heat and UV each have published safety limits, but the answer is
usually spread across three apps. This project reads the numbers, decides the verdict with fixed rules,
and asks a language model only to explain the result in plain words.

The design follows one rule: **safety decisions are plain code, the model only writes.**
A model can be wrong, and a small one on a laptop is often wrong. So the verdict (`OK`, `CAUTION`,
`AVOID`, `UNKNOWN`) comes from thresholds in `rules.py`, and the model never sets it.

## Architecture

```mermaid
flowchart LR
    U[User / curl] -->|city and note| C[Coordinator agent<br/>CrewAI crew]
    C -->|A2A message| A[Air agent<br/>rules only]
    C -->|A2A message| W[Weather agent<br/>rules only]
    A -->|Open-Meteo air quality| API1[(Open-Meteo)]
    W -->|Open-Meteo forecast| API2[(Open-Meteo)]
    C -->|verdict from rules.py| V[Verdict]
    C -->|two sentences| L[Local Qwen 1.5B<br/>Ollama]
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
- If the model is down, returns nothing, or returns a verdict label in its advice, the coordinator
  uses a fixed text for that verdict and says so in the answer (`advice_source: template`).

## What each technology does here

- **CrewAI** runs the coordinator's two small crews: agents with a role, tools and a task.
  The verdict does not depend on it; it only decides how the advice is worded.
- **A2A (Agent2Agent protocol)** lets each agent run as its own HTTP service with a public agent card
  (`/.well-known/agent-card.json`). The coordinator finds specialists by URL and sends them messages.
  It uses the official `a2a-sdk` 1.4.1.
- **Kubernetes** runs the three agents as Deployments with probes on the agent card, so a dead pod is
  restarted and a dead specialist is reported as `UNKNOWN`, never as `OK`.

## Why these choices

- **No CrewAI A2A integration.** CrewAI's `a2a` extra pins `a2a-sdk~=0.3.10`, which conflicts with `a2a-sdk` 1.4.1
  (checked with `pip install --dry-run`). The A2A calls are made by our own client inside a CrewAI tool.
- **Local model, no API key.** Ollama serves `qwen2.5:1.5b` on CPU. The 0.5B model was tested too and gave weaker advice.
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
ollama pull qwen2.5:1.5b
LLM_MODEL=openai/qwen2.5:1.5b LLM_BASE_URL=http://localhost:11434/v1 clean-air serve coordinator
```

Kubernetes: see `k8s.yaml`. Build the image, load it into the cluster, set `LLM_BASE_URL` in the
`llm` ConfigMap to an address the pods can reach, then apply the file.

## Measured results

Evaluation: `evaluation/run.py`. Eleven fixed cases with fixed readings (no live weather), real local model,
CPU only, Windows 10, 12 GB RAM. Raw output is in `results/` (not committed).

| Measure | qwen2.5:0.5b | qwen2.5:1.5b |
|---|---|---|
| Verdict matches the expected one (11 cases) | 11/11 | 11/11 |
| Specialist calls made by the model (tool use) | 0 | 0 |
| Specialist calls made by code | 22 | 22 |
| Advice accepted from the model | 8/11 | 10/11 |
| Advice replaced by the fixed text | 3/11 | 1/11 |
| Mean time per answer | 4.7 s | 5.3 s |

What these numbers say:

- **The verdict is right in all cases** because it comes from code. This row tests the rules, not the model.
- **The model never used the tools in our runs.** Both models wrote the tool call as text, or did not call a tool.
  A direct test with the OpenAI API showed the models can emit a tool call when asked explicitly, but inside the
  crew they did not do it reliably. Because code consults the specialists anyway, the system stays correct;
  the research agent is therefore not a real decision-maker yet.
- **Advice acceptance is a format check, not a quality check.** The validator checks length and that no verdict
  label appears. It does not check facts. In our reading, the 1.5B advice was reasonable in most cases, but
  it sometimes added things the data did not show (for example, rain advice when the rain value was 0).
  The 0.5B advice was weaker and sometimes just repeated the readings.

## Kubernetes run (k3s)

Run on k3s `v1.31.4` inside a privileged Docker container (`rancher/k3s:v1.31.4-k3s1`), one node,
with `clean-air-crew:1.0` imported into the cluster. Real Open-Meteo data, real A2A calls between pods.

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

**The model was not used in this run.** The pods could not reach Ollama: it listens on `127.0.0.1`
on the host, and the cluster got `Connection refused` at `172.17.0.1:11434`. So every advice text
in this run is the fixed fallback text, not model output. The run shows the rules, the A2A calls,
the self-healing, and the `UNKNOWN` path; it does not show the model inside Kubernetes. To run the model
there, Ollama must listen on an address the cluster can reach, which exposes it to the network around the host.

## Honest limits

- No authentication. Anyone who can reach the coordinator can ask it questions. Do not expose it to the internet as is.
- Not health advice. The thresholds are general public limits, not a medical assessment.
- The model did not call the specialist tools in any evaluated run; code does that. Treat CrewAI here as the
  part that writes advice, not as a planner.
- The advice is checked for form, not for truth. Read the advice before relying on it.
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
k8s.yaml                   namespace, three Deployments, Services, ConfigMap
```
