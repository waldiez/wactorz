# SPDX-License-Identifier: Apache-2.0
"""The catalogue lists the agents that come with Wactorz, and starts one when asked.

The one started here collects readings from the broker. It installs nothing and
calls nothing outside the install, so the run does not depend on a network.
"""

import re

from harness import backend, browser, waiting

RECIPE = "timeseries-collector"


def test_the_catalogue_says_what_it_has(dashboard: browser.Dashboard) -> None:
    dashboard.say("list", to="catalog")

    dashboard.expect_like(
        "catalog",
        r"Catalog agents\n\d+ total - \d+ recommended.*"
        rf"\n{RECIPE} - [^\n]+.*",
    )


def test_it_starts_the_one_asked_for(dashboard: browser.Dashboard, app: backend.Backend) -> None:
    dashboard.say(f"spawn {RECIPE}", to="catalog")

    dashboard.expect("catalog", f"'{RECIPE}' spawned and running")
    dashboard.wait_for_card(RECIPE)
    waiting.becomes_and_stays(
        lambda: app.rest.state_of(RECIPE) == "running",
        what=f"{RECIPE} to be running, and to stay so",
    )


def test_its_program_is_in_the_code_view(dashboard: browser.Dashboard) -> None:
    # The catalogue sends its program as the spawn's code, so the agent is a
    # generated one: the Code view lists it, and shows the program it runs.
    code = dashboard.show("code").page.get_by_test_id("view-code")
    code.get_by_role("link", name=re.compile(rf"^{re.escape(RECIPE)}\b")).click()

    program = re.compile(rf"^Version \d+ of {re.escape(RECIPE)}'s program$")
    code.get_by_role("region", name=program).wait_for(state="visible")
    dashboard.assert_accessible("the Code view, a program open")
