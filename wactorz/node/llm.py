# SPDX-License-Identifier: Apache-2.0
"""The LLM, as reached from a node.

The API key stays on main. An agent running here calls ``agent.llm.chat(...)``
exactly as it would anywhere, and the call goes out over the broker to main's
``main/llm_request`` bridge, which makes the real request and answers on a reply
topic. So the same generated program runs on a node and on main, and no node is
ever deployed with a credential.

This is a provider rather than a second LLM interface for that reason: the
interface generated code sees is :class:`~wactorz.agents.dynamic.api.LLMInterface`
in both places, and only what sits underneath it differs.
"""

import asyncio
import logging
import time
import uuid
from typing import TYPE_CHECKING, Any

from ..agents.llm.base import LLMProvider
from ..agents.llm.retry import FinalError, attempt_timeout
from ..core.topics import main_topic, node_topic

if TYPE_CHECKING:
    from .agent import NodeAgent

logger: logging.Logger = logging.getLogger(__name__)

#: How long a bridged call waits for main to answer. Generous rather than tight:
#: the request is queued here, travels to main, waits on a model and comes back,
#: and cutting a slow-but-healthy call short only trades one failure for another.
REQUEST_TIMEOUT_S = 60.0

#: How long a repair waits. A whole program takes a slow model minutes to write,
#: and nobody is waiting on the answer: the agent is failing already.
REPAIR_TIMEOUT_S = 240.0


class NoAnswerFromMainError(FinalError, TimeoutError):
    """Main did not answer a model request in time.

    Final: main may still be at work on it, and would make and pay for the same
    call once more.
    """

    def __init__(self, timeout: float) -> None:
        super().__init__(f"main did not answer the model request within {timeout:g} s")


class BridgeProvider(LLMProvider):
    """An LLM provider whose model runs on main, reached over MQTT."""

    def __init__(self, agent: "NodeAgent") -> None:
        self._agent = agent

    async def _complete(
        self, messages: list[dict[str, Any]], system: str = "", **kwargs: Any
    ) -> tuple[str, dict[str, Any]]:
        """Ask main to make this call, and wait for the answer it publishes back.

        The usage it reports is whatever main sent. The bridge has historically
        replied with the text alone, in which case the tokens are counted where
        they were spent — on main — rather than against the agent that asked for
        them. Reading it here is what lets that be fixed from the other side
        without touching a node.
        """
        timeout = float(kwargs.get("timeout", REQUEST_TIMEOUT_S))
        limit = attempt_timeout()
        if limit is not None:
            # Given up here first: what the limit ends is tried again, and
            # main would be asked for the same call while still at work on it.
            timeout = min(timeout, limit * 0.9)
        started = time.monotonic()
        try:
            reply = await self._agent.ask_main(
                main_topic("llm_request"),
                {"messages": messages, "system": system},
                timeout=timeout,
            )
        except Exception:
            # It never left this node -- the broker was not there to take it --
            # which is not main failing to answer, and is counted apart.
            self._agent.llm_unsent()
            raise
        # None is what a request main never answered comes back as.
        self._agent.llm_round_trip(time.monotonic() - started, answered=reply is not None)
        if reply is None:
            raise NoAnswerFromMainError(timeout)
        if not isinstance(reply, dict):
            return str(reply), {}
        usage = reply.get("usage")
        return str(reply.get("text", "")), usage if isinstance(usage, dict) else {}


async def request_over_mqtt(
    agent: "NodeAgent", topic: str, payload: dict[str, Any], timeout: float
) -> Any:
    """Publish a request that names a reply topic, and wait for the reply on it.

    The future is keyed by the reply topic in the actor's own
    ``_result_futures``, which is the same convention ``AgentAPI.send_to`` uses
    for a remote call from main — so the runner has one place to deliver a reply
    to, whichever kind of request asked for it.

    The future is cancelled on timeout and the key is dropped either way, so a reply that arrives afterwards finds
    nothing waiting and is logged rather than resolving a call that gave up.
    """
    reply_topic = node_topic(agent.node, "reply", uuid.uuid4().hex[:8])
    future: asyncio.Future[Any] = asyncio.get_event_loop().create_future()
    agent._result_futures[reply_topic] = future
    try:
        # Signed last, so the signature covers the reply topic and who is asking:
        # main answers only a node it deployed, only as that node, and only on
        # that node's own reply topics.
        request = agent.sign_request(
            {
                **payload,
                "_reply_topic": reply_topic,
                "agent": agent.name,
                "node": agent.node,
            }
        )
        await agent._mqtt_publish(topic, request)
        return await asyncio.wait_for(future, timeout=timeout)
    except TimeoutError:
        logger.warning("[%s] %s timed out after %ss", agent.name, topic, timeout)
        return None
    finally:
        agent._result_futures.pop(reply_topic, None)
