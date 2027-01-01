# clean-air-crew

**Is it a good moment to be outside, here?** A small multi-agent service that combines public air-quality
and weather data, decides the verdict with fixed safety rules, and uses a local language model to call
the specialist agents and explain the result.

It is built with **CrewAI** (the coordinator's agents), the **A2A protocol** (the agents talk over HTTP),
**Kubernetes** (k3s, with the model server running inside the cluster), and **Ollama** (a local Qwen3 model).
No API keys, no paid services.

**[Open the demo](https://lucasbetioli123.github.io/clean-air-crew/)** and ask about any city, with nothing to
install. The weather is live and the rules run in your browser. The model cannot run there, so its answers were
recorded from real runs, unedited.

[![The demo: a city, its verdict, and the advice written by the model](demo/demo.jpg)](https://lucasbetioli123.github.io/clean-air-crew/)

![CI](https://github.com/LucasBetioli123/clean-air-crew/actions/workflows/ci.yml/badge.svg)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)

## At a glance

| Area | What this project shows |
|---|---|
| **Multi-agent design** | A CrewAI coordinator that calls independent A2A specialist services. Each agent has one job and a public agent card. |
| **Kubernetes** | Deployments with health probes, self-healing when a pod dies, a `ClusterIP`-only model server, and a non-root, read-only container. Run on k3s. |
| **Local LLM serving** | Ollama inside the cluster, through its OpenAI-compatible API, with tool calling. Model choice was measured, not guessed. |
| **Decision design** | Safety verdicts come from code (thresholds from EPA, NWS and WHO). The model writes advice only. Missing data is never shown as `OK`. |
| **Testing and CI** | 35 tests with no network and no real model. Runs on every push in GitHub Actions. |
| **Honest evaluation** | 11 fixed cases, three models, measured results, and the failures are written down. |

## How it works

![Architecture](docs/architecture.svg)

1. A request (`city` and an optional note, such as "I have asthma") goes to the **coordinator**.
2. The coordinator's CrewAI crew asks the **air** and **weather** agents over A2A. The local model decides
   which tools to call. Code asks any specialist the model skipped, so no check is lost.
3. Code turns the two readings into a verdict: `OK`, `CAUTION`, `AVOID` or `UNKNOWN`.
4. The model writes two sentences of advice. For `UNKNOWN` it is not asked, and a fixed text is used.

### Example answer

This is one of the answers recorded for the demo ([`demo/answers.json`](demo/answers.json)), from a run on a laptop
with fixed readings, outside the cluster.

![Example answer](docs/example-answer.svg)

## Quick start

Requirements: Python 3.12. For the advice text, [Ollama](https://ollama.com) with `qwen3:1.7b`. Without
Ollama the coordinator still answers, with the fixed advice text (`advice_source: template`).

```bash
git clone https://github.com/LucasBetioli123/clean-air-crew
cd clean-air-crew
python -m venv .venv
. .venv/bin/activate               # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"            # installs the clean-air command and pytest
pytest -q                          # 35 tests, no network, no model
```

Start the three services, each in its own terminal:

```bash
PORT=8001 clean-air serve air
PORT=8002 clean-air serve weather
AGENT_URLS="air=http://localhost:8001,weather=http://localhost:8002" PORT=8000 clean-air serve coordinator
```

Ask from a fourth terminal:

```bash
clean-air ask "Curitiba" --note "I run at 6am and have asthma"
```

With the model, one answer takes about a minute on a CPU, so `ask` waits up to five minutes before it gives up.

The `VAR=value command` form is bash syntax. In Windows PowerShell, set the variable first, for example
`$env:PORT = "8001"`, then run the command.

For the advice from the model, pull the model once, then start the coordinator with the model settings
(the defaults already point to Ollama on `localhost:11434`):

```bash
ollama pull qwen3:1.7b
AGENT_URLS="air=http://localhost:8001,weather=http://localhost:8002" PORT=8000 LLM_MODEL=openai/qwen3:1.7b LLM_BASE_URL=http://localhost:11434/v1 clean-air serve coordinator
```

On Kubernetes, see [`k8s.yaml`](k8s.yaml). It creates the namespace, the agents and the model server.
The model pod reads its models from `/mnt/ollama-models` on the node.

## Results

Evaluation: [`evaluation/run.py`](evaluation/run.py). Eleven fixed cases with fixed readings (no live
weather), real local models, CPU only. These runs came before the advisor was given each agent's level next to its
reading (see [Problems found](#problems-found-while-running-and-the-fixes)), and before
advice that mentions medication was rejected, so the advice numbers may differ today.

![Specialist consultations made by the model](docs/consultations.svg)

| Measure | qwen2.5:0.5b | qwen2.5:1.5b | qwen3:1.7b |
|---|---|---|---|
| Verdict matches the expected one (11 cases) | 11/11 | 11/11 | 11/11 |
| Specialist calls made by the model | 0 of 22 | 0 of 22 | 22 of 22 |
| Specialist calls made by code (backup) | 22 | 22 | 0 |
| Advice accepted from the model | 8/11 | 10/11 | 10/11 |
| Mean time per answer | 4.7 s | 5.3 s | 71.0 s |

What these numbers say:

- **The verdict is correct in every run, because code produces it.** That row tests the rules. It says nothing
  about the model.
- **The Qwen2.5 models never called the tools.** The tool list was sent with each request. They wrote the
  call as JSON text in the reply, and CrewAI did not run it. Two other approaches also failed (an explicit
  instruction, and CrewAI's text-based ReAct mode), so I changed the model.
- **Qwen3 made all 22 specialist calls itself**, through structured tool calls. The code backup was not needed.
- **The advice check is simple.** It checks length, and that no verdict word and no medication appears. It does
  not check facts. Some advice is generic. Read it before relying on it.
- **Latency is the cost.** About a minute per answer on a CPU. Fine for a demo, too slow for interactive use.

## Kubernetes run (k3s)

Two runs on k3s `v1.31.4` inside a privileged Docker container, one node, with the images imported into the
cluster. Real Open-Meteo data and real A2A calls between pods.

### Run 1: agents only, no model in the cluster

Every advice text in this run is the fixed fallback text, because the model server was not in the cluster yet.
This run is where the failure checks were done.

| Step | Result |
|---|---|
| Apply `k8s.yaml` (agents only) | all pods Running and Ready |
| Ask Curitiba from inside the coordinator pod | `OK` (AQI 44, feels like 24 °C, UV 0, no rain), fixed advice text |
| Delete one `air` pod and ask 3 times right after | `OK` each time, and the pod came back |
| Scale `air` to 0 and ask | `UNKNOWN` with `[no answer from: air]`. The other readings are still shown |
| Scale `air` back to 2 and ask | `OK` again |

### Run 2: model inside the cluster

The `ollama` Deployment and its ClusterIP Service were added to `k8s.yaml`. The model was pulled into the
model directory on the node. One request from the coordinator pod:

- `advice_source: model`, both specialists asked by the model, verdict `OK`, no error.
- Advice: "Stay hydrated to prevent dehydration and ensure proper breathing during exercise. Carry your
  inhaler and wear light clothing to avoid overheating and maintain comfort." The current code would reject this
  text, because it mentions medication, and use the fixed text.

This run checked one request only. The pod-kill and scale-to-zero steps were not repeated with the model running.

### Problems found while running, and the fixes

- **Pods crashed at start.** The container's root filesystem was read-only, and the app had no writable `/tmp`.
  Fixed with an `emptyDir` at `/tmp`. CrewAI also wrote under the home directory, so `HOME=/tmp` was set in the Dockerfile.
- **Pods could not reach Ollama on the host.** Ollama listened on `127.0.0.1` only, so the cluster got
  `Connection refused`. Fixed by running the model server inside the cluster, behind a `ClusterIP` Service.
  It is not published outside the cluster.
- **The model gave unsafe advice for `UNKNOWN`.** It recommended going outside when the data was missing.
  `UNKNOWN` now always uses the fixed text, and a test checks that the model is not called.
- **The model called good air "poor".** The advisor received only "air quality index is 41" and guessed what 41
  meant. It now receives the level that the rules gave to each reading.
- **The first local model did not call tools.** The main fix was changing the model to Qwen3. The tool's argument
  schema and the task wording were also adjusted. See the results above.

## Design decisions

- **Rules decide, the model explains.** The thresholds are published limits: US EPA AQI (caution 101, avoid 151),
  NWS heat index (caution 32 °C feels-like, avoid 40 °C), WHO UV index (caution 8, avoid 11), and any rain is caution.
  Missing data never becomes `OK`.
- **No CrewAI A2A integration.** CrewAI's `a2a` extra pins `a2a-sdk` 0.3, which conflicts with the official
  `a2a-sdk` 1.4.1. The A2A calls are made by a small client inside a CrewAI tool.
- **Local model, no API key.** Qwen3 1.7B through Ollama. It is small enough for a laptop CPU, and it is the only
  tested model that made the tool calls.
- **The model server is internal.** It has a `ClusterIP` Service and no NodePort, so it is not reachable from
  outside the cluster.
- **Non-root, read-only containers.** The agents run as UID 10001 with a read-only root filesystem, all capabilities dropped,
  and no service account token.

## Limits

- **Not health advice.** The thresholds are general public limits, not a medical assessment.
- **No limit for cold or wind.** The rules check heat, UV, rain and air. A dry day at -7 °C is `OK`.
- **No authentication.** Anyone who can reach the coordinator can ask it questions. Do not expose it to the internet as is.
- **Advice is not fact-checked.** Read it before relying on it.
- **Model replies are capped at 3,072 tokens, thinking included.** While recording the demo, one reply passed 9,000
  tokens without ending. The longest normal one was about 2,200 (estimated from its duration). A reply that is empty or
  stops mid-sentence is replaced by the fixed text. This was tested with a fake model server that cuts replies, not yet
  with the real model.
- **Latency.** About a minute per answer on a CPU.
- **Dependent on Open-Meteo**, a free public service with no uptime guarantee. A failed call becomes `UNKNOWN`.
- **Tested on one Windows PC with CPU inference, and on one local k3s cluster in a Docker container.** The model
  pod's 3 GB limit was not load-tested.
- **The Ollama image is `latest`, not pinned,** and the model container runs as root inside its pod.
- **The evaluation uses fixed readings,** so it measures the decision logic and the tool use, not forecast accuracy.

## What I would do next

- Pin the Ollama image and add a resource test under load.
- Add a fact check for the advice (for example, every number in it must match a reading).
- Try a larger Qwen3 model on a GPU to see whether advice quality improves without losing latency.
- Put the Kubernetes checks in CI with a kind cluster, so the manifests are tested on every push.

## Layout

```
src/clean_air/rules.py     thresholds and verdict (no I/O)
src/clean_air/weather.py   Open-Meteo calls
src/clean_air/a2a.py       A2A servers and client
src/clean_air/crew.py      CrewAI crews, advice check, fallback text
src/clean_air/cli.py       serve and ask commands
tests/                     unit and A2A tests, no network, no model
evaluation/run.py          evaluation with real models
demo/                      the browser demo: the page, the rules in JavaScript, the recorded answers and their recorder
k8s.yaml                   namespace, agent and model Deployments, Services, ConfigMap
docs/                      images used in this README
```
