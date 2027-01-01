"""The crew logic with the model replaced by fakes. The A2A specialists are real servers."""
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from clean_air import crew
from clean_air.crew import FALLBACK, AskSpecialist, answer, check_advice, parse_specialists


def dead_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"


def model_calls_every_tool(specialists, place, results, llm):
    """What a good model does: each tool is called once, and its answer is stored by code."""
    for label, url in specialists.items():
        AskSpecialist(name=f"ask_{label}_agent", description="", label=label, url=url, place=place,
                      results=results)._run()


def model_does_nothing(specialists, place, results, llm):
    """A model that answers without calling any tool."""


def model_fails(specialists, place, results, llm):
    raise RuntimeError("connection refused")


@pytest.fixture
def run(monkeypatch, start, world):
    def go(research, advise, specialists=None, city="Curitiba", note=""):
        monkeypatch.setattr(crew, "research", research)
        monkeypatch.setattr(crew, "advise", advise)
        specialists = specialists if specialists is not None else {"air": start("air"), "weather": start("weather")}
        return answer(city, specialists, note=note, llm=object())

    return go


def test_model_calls_tools_and_advice_is_kept(run):
    result = run(model_calls_every_tool, lambda facts, llm: "Good day for a walk. Drink water.")
    assert result.verdict == "OK"
    assert result.consulted_by == {"air": "model", "weather": "model"}
    assert result.advice_source == "model" and result.advice == "Good day for a walk. Drink water."


def test_model_skipping_tools_does_not_skip_the_safety_check(run, world):
    world["us_aqi"] = 180
    result = run(model_does_nothing, lambda facts, llm: "Enjoy the air.")
    assert result.verdict == "AVOID"
    assert result.consulted_by == {"air": "code", "weather": "code"}


def test_model_outage_still_gives_the_verdict(run, world):
    world["us_aqi"] = 180

    def advisor_fails(facts, llm):
        raise RuntimeError("connection refused")  # the same outage hits both model calls

    result = run(model_fails, advisor_fails)
    assert result.verdict == "AVOID"
    assert "connection refused" in result.llm_error
    assert result.advice_source == "template" and result.advice == FALLBACK["AVOID"]


def test_advice_with_a_verdict_label_is_rejected(run):
    result = run(model_does_nothing, lambda facts, llm: "OK to go, no problem.")
    assert result.advice_source == "template" and result.advice_rejected == "contains a verdict label"
    assert result.advice == FALLBACK["OK"]


def test_empty_advice_is_rejected(run):
    result = run(model_does_nothing, lambda facts, llm: "   ")
    assert result.advice_rejected == "empty" and result.advice_source == "template"


def test_advisor_exception_falls_back(run):
    def broken(facts, llm):
        raise ValueError("bad output")

    result = run(model_does_nothing, broken)
    assert result.advice_source == "template" and "bad output" in result.llm_error


def test_missing_agent_is_named_and_never_ok(run, start, world):
    dead = dead_url()
    result = run(model_calls_every_tool, lambda facts, llm: "Fine.", specialists={"air": start("air"), "weather": dead})
    assert result.verdict == "UNKNOWN" and result.missing == ["weather"]
    assert f"[no answer from: weather]" in result.text


def test_unknown_verdict_never_asks_the_model_for_advice(run, start, world):
    asked = []
    dead = dead_url()
    result = run(model_calls_every_tool, lambda facts, llm: asked.append(facts) or "Go for a walk!",
                 specialists={"air": start("air"), "weather": dead})
    assert result.verdict == "UNKNOWN" and asked == []
    assert result.advice_source == "template" and result.advice == crew.FALLBACK["UNKNOWN"]


def test_note_reaches_the_advisor(run):
    seen = {}

    def advise(facts, llm):
        seen.update(facts)
        return "Plan a short walk."

    run(model_does_nothing, advise, note="I run at 6am with asthma")
    assert seen["note"] == "I run at 6am with asthma"
    assert seen["reasons"].startswith("air: ok, air quality index is ")
    assert "; weather: ok, it feels like " in seen["reasons"]


@pytest.fixture
def cut_model(monkeypatch):
    """A model server that stops every reply at the token limit. Yields the reply text to send and the requests it got."""
    reply, requests = {"content": ""}, []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps({"id": "1", "object": "chat.completion", "created": 1, "model": "fake", "choices": [
                {"index": 0, "finish_reason": "length", "message": {"role": "assistant", **reply}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("LLM_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    yield reply, requests
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("content,rejected,most_requests", [
    ("", "empty", 4),  # all tokens spent on thinking; CrewAI asks each agent once more
    ("Stay in the shade and", "cut off", 2),
])
def test_reply_cut_at_the_token_limit_falls_back(cut_model, start, world, content, rejected, most_requests):
    world["us_aqi"] = 180
    reply, requests = cut_model
    reply["content"] = content
    result = answer("Curitiba", {"air": start("air"), "weather": start("weather")})
    assert [r.get("max_tokens") for r in requests] == [3072] * len(requests)  # researcher and advisor both send it
    assert {bool(r.get("tools")) for r in requests} == {True, False} and len(requests) <= most_requests
    assert result.verdict == "AVOID" and result.advice == FALLBACK["AVOID"]
    assert result.advice_source == "template" and result.advice_rejected == rejected


def test_unknown_city_does_not_call_anything(run, monkeypatch):
    called = []
    monkeypatch.setattr(crew, "research", lambda *a: called.append("research"))
    result = answer("Xyzzy", {}, llm=object())
    assert "could not find" in result.text and called == []


@pytest.mark.parametrize("text,reason", [
    ("", "empty"),
    ("x" * 401, "too long"),
    ("CAUTION, take care.", "contains a verdict label"),
    ("Use asthma medication as a precaution.", "mentions medication"),
    ("Keep your inhaler with you.", "mentions medication"),
    ("Take a short walk and drink", "cut off"),
    ("Take a short walk and drink water.", None),
])
def test_check_advice(text, reason):
    assert check_advice(text) == reason


def test_parse_specialists():
    assert parse_specialists("air=http://air:8000,weather=http://weather:8000") == {
        "air": "http://air:8000", "weather": "http://weather:8000"}
