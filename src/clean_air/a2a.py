"""A2A (Agent2Agent) transport: an agent card, a JSON-RPC endpoint, and a client that asks another agent."""
import sys

import httpx
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers import get_data_parts, get_message_text, new_data_message, new_text_message
from a2a.server.agent_execution import AgentExecutor
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill, Role, SendMessageRequest
from starlette.applications import Starlette

from clean_air.rules import LEVELS

SKILL = "outdoor-check"
TIMEOUT = 8


async def send(agent, message, timeout=TIMEOUT * 3):
    """Send one A2A message to an agent (URL or card) and return its reply."""
    async with httpx.AsyncClient(timeout=timeout) as http:
        client = await create_client(agent=agent, client_config=ClientConfig(streaming=False, httpx_client=http))
        async for event in client.send_message(SendMessageRequest(message=message)):
            return event.message


async def consult(url, place):
    """Read the card, check the skill, delegate. Any failure returns None, which means 'no opinion'."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as http:
            card = await A2ACardResolver(http, url).get_agent_card()
        if SKILL not in [skill.id for skill in card.skills]:
            raise ValueError(f"{card.name} does not offer {SKILL}")
        reply = await send(card, new_data_message(place, role=Role.ROLE_USER))
        opinion = get_data_parts(reply.parts)[0]
        LEVELS.index(opinion["level"])  # rejects anything that is not a known level
        return opinion
    except Exception as error:
        print(f"no opinion from {url}: {error!r}", file=sys.stderr, flush=True)
        return None


class Specialist(AgentExecutor):
    """Answers one structured question with a rule-based check. No model involved."""

    def __init__(self, check):
        self.check = check

    async def execute(self, context, event_queue):
        place = get_data_parts(context.message.parts)[0]
        await event_queue.enqueue_event(new_data_message(await self.check(place), context_id=context.context_id))

    async def cancel(self, context, event_queue):
        raise NotImplementedError("answers are immediate, there is nothing to cancel")


class Coordinator(AgentExecutor):
    """Runs the CrewAI crew. The executor is injected so the transport does not depend on the crew."""

    def __init__(self, answer):
        self.answer = answer

    async def execute(self, context, event_queue):
        request = get_message_text(context.message).strip()
        text = await self.answer(request) if request else "Tell me the name of a city."
        await event_queue.enqueue_event(new_text_message(text, context_id=context.context_id))

    async def cancel(self, context, event_queue):
        raise NotImplementedError("answers are immediate, there is nothing to cancel")


def build_app(name, url, executor, skill, description, mode):
    card = AgentCard(
        name=f"{name} agent", description=description, version="1.0.0",
        default_input_modes=[mode], default_output_modes=[mode], capabilities=AgentCapabilities(streaming=False),
        supported_interfaces=[AgentInterface(url=url, protocol_binding="JSONRPC", protocol_version="1.0")],
        skills=[AgentSkill(id=skill, name=skill, description=description, tags=["outdoor"])],
    )
    handler = DefaultRequestHandler(agent_executor=executor, task_store=InMemoryTaskStore(), agent_card=card)
    return Starlette(routes=[*create_agent_card_routes(card), *create_jsonrpc_routes(handler, rpc_url="/")])
