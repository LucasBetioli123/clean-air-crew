import asyncio
import socket

from a2a.helpers import get_message_text, new_text_message
from a2a.types import Role

from clean_air import a2a
from clean_air.cli import build


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def place():
    return {"latitude": -25.4, "longitude": -49.3}


def test_specialist_answers_over_a2a(start, world):
    opinion = asyncio.run(a2a.consult(start("air"), place()))
    assert opinion == {"level": "ok", "reason": "air quality index is 30"}


def test_agent_that_is_down_gives_no_opinion(start, world):
    assert asyncio.run(a2a.consult(f"http://127.0.0.1:{free_port()}", place())) is None


def test_agent_without_the_skill_is_not_used(start, world):
    assert asyncio.run(a2a.consult(start("coordinator"), place())) is None


def test_invalid_level_from_an_agent_is_rejected(start, world, monkeypatch):
    async def bad_check(place):
        return {"level": "fine", "reason": "made up"}

    url = f"http://127.0.0.1:{free_port()}"
    import uvicorn, threading, time
    server = uvicorn.Server(uvicorn.Config(a2a.build_app("air", url, a2a.Specialist(bad_check), a2a.SKILL,
                                                         "bad", "application/json"), port=int(url.rsplit(":", 1)[1]), log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    try:
        assert asyncio.run(a2a.consult(url, place())) is None
    finally:
        server.should_exit = True


def test_coordinator_card_is_served(start, world):
    url = start("coordinator")
    reply = asyncio.run(a2a.send(url, new_text_message("", role=Role.ROLE_USER)))
    assert get_message_text(reply) == "Tell me the name of a city."
