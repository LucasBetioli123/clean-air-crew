"""No test touches the network or a real model. Specialists run as real HTTP servers; weather data is fixed."""
import os
import socket
import threading
import time

os.environ.setdefault("OTEL_SDK_DISABLED", "true")  # CrewAI would send telemetry
import pytest  # noqa: E402
import uvicorn

from clean_air import weather
from clean_air.cli import build


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(autouse=True)
def no_crew_peers(monkeypatch):
    monkeypatch.setenv("AGENT_URLS", "")  # the coordinator reads this when it is built; tests set it when needed


@pytest.fixture
def start():
    servers = []

    def run(role):
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        server = uvicorn.Server(uvicorn.Config(build(role, url), port=port, log_level="warning"))
        threading.Thread(target=server.run, daemon=True).start()
        while not server.started:
            time.sleep(0.02)
        servers.append(server)
        return url

    yield run
    for server in servers:
        server.should_exit = True


@pytest.fixture
def world(monkeypatch):
    """Fixed Open-Meteo answers. Change the dict to change what the specialists see."""
    now = {"us_aqi": 30, "apparent_temperature": 24, "uv_index": 2, "precipitation": 0}

    async def fake(url, **params):
        if "geocoding" in url:
            known = params["name"] == "Curitiba"
            return {"results": [{"name": "Curitiba", "latitude": -25.4, "longitude": -49.3}]} if known else {}
        return {"current": now}

    monkeypatch.setattr(weather, "get_json", fake)
    return now
