"""Records real model runs for the browser demo (demo/index.html).

The page computes the verdict itself, on live data. It cannot run the model, so this script runs the whole
crew once for every combination of conditions, then the advisor once more for each person's note (the researcher
never sees the note). It saves what the model wrote, unedited.
Needs Ollama running with the model pulled:  python demo/record.py
It can be stopped and started again: finished runs are kept.
"""
import json
import os
import pathlib
import socket
import threading
import time
from itertools import product
from unittest.mock import patch

os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
import uvicorn  # noqa: E402
from openai.resources.chat.completions import Completions  # noqa: E402

from clean_air import a2a, crew, weather  # noqa: E402
from clean_air.cli import build  # noqa: E402
from clean_air.crew import DEFAULT_MODEL, FALLBACK, answer, check_advice, make_llm  # noqa: E402

OUT = pathlib.Path(__file__).with_name("answers.json")
NOTES = ["", "I run at 6am and have asthma", "I am taking my kids to the park", "I work outdoors all day"]
AIR = {"ok": 41, "caution": 120, "avoid": 170, "off": 41}
CALM = {"feels": 24, "uv": 3, "rain": 0}
WEATHER = {  # every set of reasons rules.py can report
    "ok": CALM, "ok:cold": CALM | {"feels": -5},  # no limit for cold, but the model reads the temperature
    "caution:heat": CALM | {"feels": 35}, "caution:uv": CALM | {"uv": 9}, "caution:rain": CALM | {"rain": 1.5},
    "caution:heat+uv": CALM | {"feels": 35, "uv": 9}, "caution:heat+rain": CALM | {"feels": 35, "rain": 1.5},
    "caution:uv+rain": CALM | {"uv": 9, "rain": 1.5}, "caution:heat+uv+rain": {"feels": 35, "uv": 9, "rain": 1.5},
    "avoid:heat": CALM | {"feels": 42}, "avoid:uv": CALM | {"uv": 12}, "avoid:heat+uv": CALM | {"feels": 42, "uv": 12},
    "off": CALM,
}
READING, FACTS, STEPS = {}, {}, []
STARTED, ADVISING = 0.0, False


async def fixed_readings(url, **params):
    if "geocoding" in url:
        return {"results": [{"name": "your city", "latitude": 0.0, "longitude": 0.0}]}
    return {"current": {"us_aqi": READING["aqi"], "apparent_temperature": READING["feels"],
                        "uv_index": READING["uv"], "precipitation": READING["rain"]}}


def step(who, began, **more):
    STEPS.append({"who": who, "from": round(began - STARTED, 2), "to": round(time.time() - STARTED, 2), **more})


original_create, original_consult, original_advise = Completions.create, a2a.consult, crew.advise


def timed_create(self, *args, **kwargs):
    began = time.time()
    response = original_create(self, *args, **kwargs)
    message = (response.parse() if hasattr(response, "parse") else response).choices[0].message
    step("advisor" if ADVISING else "researcher", began,
         calls=[call.function.name for call in message.tool_calls or []])
    return response


async def timed_consult(url, place):
    began = time.time()
    opinion = await original_consult(url, place)
    step(NAMES[url], began, reply=opinion)
    return opinion


def kept_advise(facts, llm):
    global ADVISING
    ADVISING = True
    FACTS.update(facts)  # reused for the other notes
    return original_advise(facts, llm)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(role):
    url = f"http://127.0.0.1:{free_port()}"
    server = uvicorn.Server(uvicorn.Config(build(role, url), port=int(url.rsplit(":", 1)[1]), log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    return url


if __name__ == "__main__":
    up = {"air": start("air"), "weather": start("weather")}
    down = {role: f"http://127.0.0.1:{free_port()}" for role in up}
    NAMES = {url: role for urls in (up, down) for role, url in urls.items()}
    saved = json.loads(OUT.read_text(encoding="utf-8"))["runs"] if OUT.exists() else []
    done = {(r["air"], r["weather"]) for r in saved}
    with patch.object(weather, "get_json", fixed_readings), patch.object(a2a, "consult", timed_consult), \
            patch.object(Completions, "create", timed_create), patch.object(crew, "advise", kept_advise):
        for air, sky in product(AIR, WEATHER):
            if (air, sky) in done:
                continue
            READING.update(WEATHER[sky], aqi=AIR[air])
            urls = {"air": (down if air == "off" else up)["air"], "weather": (down if sky == "off" else up)["weather"]}
            STEPS.clear()
            STARTED, ADVISING = time.time(), False
            result = answer("your city", urls)
            seconds, steps = round(time.time() - STARTED, 1), list(STEPS)
            if result.llm_error:
                raise SystemExit(f"The model failed, nothing saved for this run: {result.llm_error}")
            advice = [{"note": "", "text": result.advice, "source": result.advice_source, "rejected": result.advice_rejected}]
            for note in NOTES[1:] if result.verdict != "UNKNOWN" else []:  # UNKNOWN never asks the model for advice
                text = original_advise(FACTS | {"note": note}, make_llm())
                rejected = check_advice(text)
                advice.append({"note": note, "text": FALLBACK[result.verdict] if rejected else text.strip(),
                               "source": "template" if rejected else "model", "rejected": rejected})
            saved.append({"air": air, "weather": sky, "readings": dict(READING), "verdict": result.verdict,
                          "reasons": result.reasons, "missing": result.missing, "consulted_by": result.consulted_by,
                          "seconds": seconds, "steps": steps, "advice": advice})
            OUT.write_text(json.dumps({"model": os.environ.get("LLM_MODEL", DEFAULT_MODEL).split("/")[-1],
                                       "runs": saved}, ensure_ascii=False, indent=1), encoding="utf-8")
            print(len(saved), air, sky, result.verdict, seconds, [a["source"] for a in advice], flush=True)
