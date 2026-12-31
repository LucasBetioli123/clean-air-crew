"""Usage:
  clean-air serve air|weather|coordinator        # env: PORT, PUBLIC_URL, AGENT_URLS, LLM_MODEL, LLM_BASE_URL
  clean-air ask "Curitiba" [--note "..."]        # env: COORDINATOR_URL (default http://localhost:8000)
"""
import asyncio
import os
import sys

import uvicorn
from a2a.helpers import get_message_text, new_text_message
from a2a.types import Role

from clean_air import a2a
from clean_air.crew import answer, parse_specialists
from clean_air.weather import check_air, check_weather


def build(role, url):
    if role == "air":
        return a2a.build_app("air", url, a2a.Specialist(check_air), a2a.SKILL,
                             "Says if the air is good enough to be outside", "application/json")
    if role == "weather":
        return a2a.build_app("weather", url, a2a.Specialist(check_weather), a2a.SKILL,
                             "Says if heat, UV or rain are a problem", "application/json")
    specialists = parse_specialists(os.environ["AGENT_URLS"])

    async def crew_answer(text):
        city, _, note = text.partition("\n")  # first line is the city, the rest is the person's note
        return (await asyncio.to_thread(answer, city.strip(), specialists, note.strip())).text

    return a2a.build_app("coordinator", url, a2a.Coordinator(crew_answer), "go-outside",
                         "Runs a CrewAI crew that asks the specialists over A2A and writes advice",
                         "text/plain")


ANSWER_TIMEOUT = 300  # the coordinator waits for the model; one answer takes about a minute on a CPU


def ask(url, city, note=""):
    text = f"{city}\n{note}".strip() if note else city
    reply = asyncio.run(a2a.send(url, new_text_message(text, role=Role.ROLE_USER), timeout=ANSWER_TIMEOUT))
    return get_message_text(reply)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) >= 2 and argv[0] == "serve" and argv[1] in ("air", "weather", "coordinator"):
        port = int(os.environ.get("PORT", 8000))
        url = os.environ.get("PUBLIC_URL", f"http://localhost:{port}")
        uvicorn.run(build(argv[1], url), host="0.0.0.0", port=port)
    elif len(argv) >= 2 and argv[0] == "ask":
        note = argv[argv.index("--note") + 1] if "--note" in argv else ""
        print(ask(os.environ.get("COORDINATOR_URL", "http://localhost:8000"), argv[1], note))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
