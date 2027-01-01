"""CrewAI crew: a researcher calls the specialist agents over A2A, an advisor writes the advice.

Who decides what:
- Code (rules.py) computes the verdict from the A2A answers. The model never sets it.
- Code consults any specialist the model did not call, so a safety check is never skipped.
- The model writes two sentences of advice. Code rejects advice that contains a verdict label, mentions medication
  or was cut off, and falls back to a fixed text for each verdict.
"""
import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")  # otherwise CrewAI waits for a y/N answer on a terminal
from crewai import LLM, Agent, Crew, Process, Task  # noqa: E402
from crewai.llms.base_llm import EmptyLLMResponseError  # noqa: E402
from crewai.tools import BaseTool
from pydantic import BaseModel, ConfigDict, Field

from clean_air import a2a, weather
from clean_air.rules import verdict

DEFAULT_MODEL = "openai/qwen3:1.7b"  # Qwen3 1.7B served by Ollama's OpenAI-compatible API (the only tested model that called the specialist tools)
FALLBACK = {
    "OK": "Conditions look fine. Go ahead and take water with you.",
    "CAUTION": "Take breaks and water. If you have a lung or heart condition, ask your doctor before going out.",
    "AVOID": "Better to stay indoors or wait. If you must go out, keep it short and avoid strenuous effort.",
    "UNKNOWN": "Not enough information to be sure. Check a local weather or air-quality service before going out.",
}


def make_llm():
    return LLM(
        model=os.environ.get("LLM_MODEL", DEFAULT_MODEL),
        base_url=os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1"),
        api_key=os.environ.get("LLM_API_KEY", "ollama"),  # local Ollama ignores it; set a real key for a hosted API
        context_window_size=8192,
        temperature=0,
        # Thinking counts too. The longest recorded call took an estimated 2,200 tokens; one call never ended. Prompt
        # (about 600) plus this limit still fits the 4,096-token context Ollama used here.
        max_tokens=3072,
    )


def parse_specialists(value):
    """'air=http://air:8000,weather=http://weather:8000' -> {'air': 'http://air:8000', ...}"""
    return dict(item.split("=", 1) for item in value.split(",") if item)


class NoArgs(BaseModel):
    # Small models often add an argument the tool does not take. Accept it and ignore it, instead of failing the call.
    model_config = ConfigDict(extra="allow")


class AskSpecialist(BaseTool):
    """A2A call to one specialist. Every answer is stored by code in `results`, not taken from model text."""

    name: str
    description: str
    label: str
    url: str
    place: dict = Field(default_factory=dict)
    results: Any = None  # typed Any so Pydantic keeps the caller's dict instead of copying it
    args_schema: type[BaseModel] = NoArgs

    def _run(self, **_ignored) -> str:
        opinion = asyncio.run(a2a.consult(self.url, self.place))
        self.results[self.label] = opinion
        return json.dumps(opinion) if opinion else f"The {self.label} agent did not answer."


# Both agents use max_retry_limit=0: at temperature 0 a retry repeats the same endless reply. CrewAI still asks once more
# after an empty one.
def research(specialists, place, results, llm):
    tools = [
        AskSpecialist(name=f"ask_{label}_agent", description=f"Ask the {label} agent for its verdict on the place. Takes no arguments.",
                      label=label, url=url, place=place, results=results)
        for label, url in specialists.items()
    ]
    researcher = Agent(
        role="Field Researcher",
        goal="Get every specialist agent's verdict for the place by calling each of your tools once.",
        backstory="You relay what the specialist agents report. You never judge the air or the weather yourself.",
        tools=tools, llm=llm, max_iter=4, allow_delegation=False, verbose=False, max_retry_limit=0,
    )
    # Explicit wording: with a vague instruction the small models answered without calling any tool.
    task = Task(description="You must call each of your tools now, one at a time, before you write anything. "
                            "Do not write an answer until every tool has returned. Then reply with one line naming the tools that answered.",
                expected_output="One line naming the tools that answered.", agent=researcher)
    Crew(agents=[researcher], tasks=[task], process=Process.sequential, verbose=False).kickoff()


def advise(facts, llm):
    advisor = Agent(
        role="Outdoor Advisor",
        goal="Write two short, plain sentences of practical advice that fit the verdict and the person's note.",
        backstory="You help people decide whether to go outside. You give no medical diagnosis: for a health "
                  "condition, you tell them to ask a doctor. You never write a verdict word in capital letters.",
        tools=[], llm=llm, max_iter=2, allow_delegation=False, verbose=False, max_retry_limit=0,
    )
    task = Task(description="Place: {city}. Verdict: {verdict}. Reasons: {reasons}. Person's note: {note}",
                expected_output="Two short plain sentences.", agent=advisor)
    try:
        return Crew(agents=[advisor], tasks=[task], process=Process.sequential, verbose=False).kickoff(inputs=facts).raw
    except EmptyLLMResponseError:  # it used up max_tokens while still thinking
        return ""


def check_advice(text):
    """Return None when the advice can be shown, otherwise the reason it was rejected."""
    text = (text or "").strip()
    if not text:
        return "empty"
    if len(text) > 400:
        return "too long"
    if re.search(r"\b(OK|CAUTION|AVOID|UNKNOWN)\b", text):
        return "contains a verdict label"
    if re.search(r"\b(medicat|medicine|inhaler)", text, re.I):  # that is for a doctor to say
        return "mentions medication"
    if not re.search(r"[.!?][\"')*]*$", text):  # max_tokens stopped it in the middle of a sentence
        return "cut off"
    return None


@dataclass
class Answer:
    city: str
    text: str
    verdict: str | None = None
    reasons: str = ""
    missing: list = field(default_factory=list)
    consulted_by: dict = field(default_factory=dict)  # specialist -> "model" or "code"
    advice: str = ""
    advice_source: str = ""  # "model" or "template"
    advice_rejected: str | None = None
    llm_error: str | None = None


def answer(city, specialists, note="", llm=None):
    llm = llm or make_llm()
    place = asyncio.run(weather.geocode(city))
    if not place:
        return Answer(city, f"I could not find a place called {city!r}.")

    results, consulted_by, llm_error = {}, {}, None
    try:
        research(specialists, place, results, llm)
    except Exception as error:  # a model outage must not stop the safety check
        llm_error = repr(error)
    for label in results:
        consulted_by[label] = "model"
    for label, url in specialists.items():
        if label not in results:  # the model skipped it, so code asks directly
            results[label] = asyncio.run(a2a.consult(url, place))
            consulted_by[label] = "code"

    result, reasons, missing = verdict(results)
    # With the bare number, the model called an air index of 41 "poor". The level next to it stops that.
    reported = "; ".join(f"{label}: {o['level']}, {o['reason']}" if o else f"{label}: no answer" for label, o in results.items())
    facts = {"city": place["name"], "verdict": result, "reasons": reported, "note": note or "none"}
    advice, rejected = "", None
    if result != "UNKNOWN":  # missing data: the model must not reassure, so the fixed text is used
        try:
            advice = advise(facts, llm)
            rejected = check_advice(advice)
        except Exception as error:
            advice, rejected = "", repr(error)
            llm_error = llm_error or rejected
    if result == "UNKNOWN" or rejected:
        advice_source, advice = "template", FALLBACK[result]
    else:
        advice_source = "model"
        advice = advice.strip()

    text = f"{place['name']}: {result}. {reasons}"
    text += f" [no answer from: {', '.join(missing)}]" if missing else ""
    text += f"\nAdvice: {advice}"
    return Answer(place["name"], text, result, reasons, missing, consulted_by, advice, advice_source, rejected, llm_error)
