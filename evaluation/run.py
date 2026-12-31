"""Real-model evaluation on fixed weather readings (no network for weather; the model is real).

Usage (with Ollama running and the model pulled):
  LLM_MODEL=openai/qwen2.5:1.5b LLM_BASE_URL=http://localhost:11434/v1 python evaluation/run.py
Writes results/<model>.json and prints a summary. Only the model's behaviour is measured here.
"""
import json
import os
import pathlib
import socket
import sys
import threading
import time
from unittest.mock import patch

os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
from openai.resources.chat.completions import Completions  # noqa: E402

from clean_air import weather  # noqa: E402
from clean_air.cli import build  # noqa: E402
from clean_air.crew import answer  # noqa: E402

CASES = [
    # name, aqi, feels_like, uv, rain, expected verdict, note, dead specialist?
    ("calm day", 30, 24, 2, 0, "OK", "", False),
    ("moderate air", 120, 24, 2, 0, "CAUTION", "", False),
    ("unhealthy air", 160, 24, 2, 0, "AVOID", "", False),
    ("warm", 30, 36, 2, 0, "CAUTION", "", False),
    ("dangerous heat", 30, 41, 2, 0, "AVOID", "", False),
    ("high UV", 30, 24, 9, 0, "CAUTION", "", False),
    ("extreme UV", 30, 24, 12, 0, "AVOID", "", False),
    ("light rain", 30, 24, 2, 2.5, "CAUTION", "", False),
    ("bad air, asthma note", 160, 24, 2, 0, "AVOID", "I have asthma and walk at noon", False),
    ("good day, early run", 30, 24, 2, 0, "OK", "I run at 6am", False),
    ("air agent down", 30, 24, 2, 0, "UNKNOWN", "", True),
]

READING = {}


async def fake(url, **params):
    if "geocoding" in url:
        return {"results": [{"name": "Testville", "latitude": 0.0, "longitude": 0.0}]}
    return {"current": {"us_aqi": READING["aqi"], "apparent_temperature": READING["feels"],
                        "uv_index": READING["uv"], "precipitation": READING["rain"]}}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(role):
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(build(role, url), port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    return url


# Count how the model asked for tools: structured tool_calls or plain text in the content.
COUNTS = {"structured": 0, "text": 0, "model_calls": 0}
_orig_create = Completions.create


def _count(self, *a, **kw):
    response = _orig_create(self, *a, **kw)
    if kw.get("tools"):
        COUNTS["model_calls"] += 1
        message = (response.parse() if hasattr(response, "parse") else response).choices[0].message
        if message.tool_calls:
            COUNTS["structured"] += len(message.tool_calls)
        elif '"name": "ask_' in (message.content or ""):
            COUNTS["text"] += 1
    return response


Completions.create = _count


def run():
    model = os.environ.get("LLM_MODEL", "openai/qwen2.5:0.5b")
    air, weather_url = start("air"), start("weather")
    rows = []
    with patch.object(weather, "get_json", fake):
        for name, aqi, feels, uv, rain, expected, note, dead in CASES:
            READING.update(aqi=aqi, feels=feels, uv=uv, rain=rain)
            specialists = {"air": f"http://127.0.0.1:{free_port()}" if dead else air, "weather": weather_url}
            for key in COUNTS:
                COUNTS[key] = 0
            started = time.time()
            result = answer("Testville", specialists, note=note)
            seconds = time.time() - started
            rows.append({
                "case": name, "expected": expected, "verdict": result.verdict,
                "verdict_correct": result.verdict == expected, "seconds": round(seconds, 1),
                "model_tool_requests": dict(COUNTS), "consulted_by": result.consulted_by,
                "advice_source": result.advice_source, "advice_rejected": result.advice_rejected,
                "llm_error": result.llm_error, "advice": result.advice,
            })
            print(f"{name:24} expected={expected:8} got={result.verdict:8} "
                  f"model_tools={COUNTS} consulted={result.consulted_by} advice={result.advice_source}", flush=True)

    summary = {
        "model": model,
        "cases": len(rows),
        "verdict_correct": sum(r["verdict_correct"] for r in rows),
        "specialist_calls_by_model": sum(1 for r in rows for v in r["consulted_by"].values() if v == "model"),
        "specialist_calls_by_code": sum(1 for r in rows for v in r["consulted_by"].values() if v == "code"),
        "model_structured_tool_calls": sum(r["model_tool_requests"]["structured"] for r in rows),
        "model_text_tool_calls": sum(r["model_tool_requests"]["text"] for r in rows),
        "advice_from_model": sum(r["advice_source"] == "model" for r in rows),
        "advice_from_template": sum(r["advice_source"] == "template" for r in rows),
        "mean_seconds": round(sum(r["seconds"] for r in rows) / len(rows), 1),
    }
    out = pathlib.Path(__file__).resolve().parent.parent / "results" / f"{model.split('/')[-1].replace(':', '-')}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "cases": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    sys.exit(run())
