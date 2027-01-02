# SPDX-License-Identifier: Apache-2.0
"""Asked for an agent, main starts one; it gets a card, and it answers for itself."""

import json
import re
import time

from harness import backend, browser, waiting
from harness.probe import Broker
from harness.run import Run
from model import WORDS_QUESTION

from wactorz.core.actor import derive_actor_id

#: What the person types for the typist.
TYPED = "Swapped the filter, and reset the damper."


def test_main_starts_the_agent_it_was_asked_for(
    dashboard: browser.Dashboard, app: backend.Backend
) -> None:
    dashboard.say("please start a greeter", to="main")

    # What the model wrote, without the block that asks for the agent, and
    # then main's own account of what it did with it.
    dashboard.expect_like(
        "main",
        r"I'll set that up\.\n+"
        r"ℹ️ Spawned 'greeter' — will auto-restore on restart",
    )
    dashboard.wait_for_card("greeter")
    waiting.becomes_and_stays(
        lambda: app.rest.state_of("greeter") == "running",
        what="greeter to be running, and to stay so",
    )


def test_the_new_agent_answers_for_itself(dashboard: browser.Dashboard) -> None:
    dashboard.say("good morning", to="greeter")

    dashboard.expect("greeter", "Good morning to you too.")


def test_main_knows_nothing_of_that_conversation(dashboard: browser.Dashboard) -> None:
    # Each agent has a thread of its own: what was said to one is not shown as
    # said to another.
    assert all(said.sender == "greeter" for said in dashboard.read_thread_of("greeter").said())
    assert "good morning" not in dashboard.read_thread_of("main").sent()


def test_an_agent_asks_for_words_and_is_answered_from_the_inbox(
    dashboard: browser.Dashboard, app: backend.Backend
) -> None:
    # On main, as the journey's agents are: one on a node cannot ask for words yet.
    dashboard.say("start a typist here", to="main")
    dashboard.expect_like(
        "main", r"Starting it\.\n+ℹ️ Spawned 'typist' — will auto-restore on restart"
    )
    waiting.until(
        lambda: WORDS_QUESTION in dashboard.question_from("typist"),
        what="the typist's question in a notice",
        timeout=60,
    )

    # The notice has no answers of its own: it leads to the Inbox.
    dashboard.answer_notice("typist", "Answer in the Inbox")
    assert WORDS_QUESTION in dashboard.inbox_card_text(WORDS_QUESTION)
    dashboard.assert_accessible("the Inbox, with a question asked for words")
    dashboard.answer_in_inbox_in_words(WORDS_QUESTION, TYPED)

    # In the typist's thread: the question, with the words under it, then what it said of them.
    dashboard.open_from_list("typist")
    dashboard.expect_like("typist", rf"{re.escape(WORDS_QUESTION)}\s*✓ {re.escape(TYPED)}")
    dashboard.expect("typist", f"typed: {TYPED}")
    waiting.until(
        lambda: app.rest.state_of("typist") is None,
        what="the typist to end itself once it has its answer",
        timeout=60,
    )


def test_an_agent_that_ends_itself_leaves_the_dashboard_once(
    dashboard: browser.Dashboard, app: backend.Backend
) -> None:
    # The ending a planner and a one-off actuator have: the agent unregisters,
    # stops and withdraws its manifest. Its card must go once and stay gone; one
    # that goes and comes back in between is the blink this guards against.
    dashboard.say("start a finisher here", to="main")
    dashboard.expect_like(
        "main",
        r"Starting it\.\n+"
        r"ℹ️ Spawned 'finisher' — will auto-restore on restart",
    )
    dashboard.watch_card("finisher")

    waiting.until(
        lambda: "removed" in dashboard.card_comings_and_goings("finisher"),
        what="the finisher's card to go once it has ended itself",
        timeout=60,
    )
    # Past the REST reconcile and the page's tombstone expiry, either of which
    # could put a card back.
    waiting.holds_for(
        lambda: dashboard.card_comings_and_goings("finisher")[-1] == "removed",
        what="the finisher's card staying gone",
        window=35,
        interval=1,
    )
    seen = dashboard.card_comings_and_goings("finisher")
    assert seen.count("removed") == 1, seen
    waiting.until(
        lambda: app.rest.state_of("finisher") is None,
        what="the server to have forgotten the finisher",
    )


def test_a_one_shot_schedule_leaves_the_dashboard_once_it_is_done(
    dashboard: browser.Dashboard, app: backend.Backend
) -> None:
    # A once-schedule ends itself from a task of its own after it is done. It may
    # be gone before the page draws it; whatever was drawn must go and stay gone.
    dashboard.say("start a reminder here", to="main")
    dashboard.expect_like("main", r"(?s)Setting it\..*")
    dashboard.watch_card("reminder")

    waiting.until(
        lambda: "reminder" not in dashboard.card_names(),
        what="the reminder's card to go once it is done",
        timeout=30,
        interval=0.5,
    )
    waiting.holds_for(
        lambda: "reminder" not in dashboard.card_names(),
        what="the reminder's card staying gone",
        window=35,
        interval=1,
    )
    # Gone means gone: once its card went, it did not come back.
    seen = dashboard.card_comings_and_goings("reminder")
    if "removed" in seen:
        assert "added" not in seen[seen.index("removed") :], seen
    waiting.until(
        lambda: app.rest.state_of("reminder") is None,
        what="the server to have forgotten the reminder",
    )


def test_the_planner_is_reached_by_its_name(dashboard: browser.Dashboard) -> None:
    # No agent is called that: main makes a planner for what follows the name.
    dashboard.say("@planner count the beans in the old blue jar", to="main")
    dashboard.expect_like("main", r"(?s).*There are seven beans\.\s*")


def test_a_planner_leaves_the_dashboard_once_it_has_answered(
    dashboard: browser.Dashboard, app: backend.Backend, run: Run
) -> None:
    # A planner lives for one request. Its card must go soon after main has its
    # answer -- not when the planner's lifetime cap runs out -- once, and for good.
    with Broker(run) as broker:
        broker.subscribe("agents/+/manifest")
        dashboard.say("plan: count the beans in the old blue jar", to="main")
        dashboard.expect_like("main", r"(?s).*There are seven beans\.\s*")
        dashboard.watch_cards_named_like("planner-")

        def planner_cards() -> set[str]:
            return {name for name in dashboard.card_names() if name.startswith("planner-")}

        try:
            waiting.until(
                lambda: not planner_cards(),
                what="the planner's card to go once it has answered",
                timeout=20,
                interval=0.5,
            )
        except waiting.ConditionTimeout as stuck:
            # What the page shows and saw, and whether the planner's withdrawal --
            # the one signal that takes its card away -- ever reached the broker.
            states = {name: dashboard.card_state(name) for name in planner_cards()}
            withdrawals = [topic for topic, payload in broker.messages if not payload.strip()]
            raise AssertionError(
                f"{stuck}; cards {states}, seen {dashboard.cards_named_like('planner-')}, "
                f"withdrawals on the broker {withdrawals}"
            ) from stuck

    waiting.holds_for(
        lambda: not planner_cards(),
        what="no planner card coming back",
        window=35,
        interval=1,
    )
    # Gone means gone: no card that went came back.
    for name, seen in dashboard.cards_named_like("planner-").items():
        if "removed" in seen:
            assert "added" not in seen[seen.index("removed") :], (name, seen)
    waiting.until(
        lambda: not any(str(a.get("name", "")).startswith("planner-") for a in app.rest.agents()),
        what="the server to have forgotten the planner",
    )


def test_another_servers_agent_on_the_same_broker_keeps_its_card(
    dashboard: browser.Dashboard, run: Run
) -> None:
    # Two installs sharing a broker hear each other's agents. This server never
    # lists the other's in its REST answer, and its heartbeats carry no node, so
    # the page took it for a local agent the server had forgotten: removed on
    # every reconcile, back on the next heartbeat. A card that comes and goes.
    name = "neighbour"
    actor_id = derive_actor_id(name)

    def heartbeat(broker: Broker) -> None:
        payload = {
            "actor_id": actor_id,
            "name": name,
            "timestamp": time.time(),
            "state": "running",
            "memory_mb": 0.1,
            "task": "Publishes hello message every 5 seconds",
            "protected": False,
            "essential": False,
            "node": None,
        }
        broker.publish(f"agents/{actor_id}/heartbeat", json.dumps(payload))

    with Broker(run) as broker:
        heartbeat(broker)
        dashboard.wait_for_card(name)
        dashboard.watch_card(name)
        # Three of the page's reconciles with the server's list, heartbeating
        # every five seconds as an agent does.
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            heartbeat(broker)
            time.sleep(5)
        assert dashboard.card_comings_and_goings(name) == ["present"]

        # Its ending, as any agent's: the manifest withdrawn. The card goes, once.
        broker.publish(f"agents/{actor_id}/manifest", "", retain=True)
        waiting.until(
            lambda: dashboard.card_comings_and_goings(name)[-1:] == ["removed"],
            what="the neighbour's card to go once its manifest is withdrawn",
        )
    assert dashboard.card_comings_and_goings(name) == ["present", "removed"]
