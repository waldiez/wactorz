# SPDX-License-Identifier: Apache-2.0
"""The dashboard in Firefox and in WebKit, Safari's engine, as the journeys check it in Chromium.

Each browser draws form controls, focus and text its own way, and that is where a
page that passes in one fails in another. So here every view, at the desktop's
size and at each narrow one, passes the same accessibility checks, shows where
keyboard focus is, and reports no error of its own. The other journeys run in
Chromium alone; this one is about the browsers, so it only looks.

It comes last, so the views have what the journeys before it left in them.
"""

from collections.abc import Iterator

import pytest
from harness import backend, browser
from harness import run as runs

#: The browsers besides Chromium; `make e2e-setup` installs them.
BROWSERS = ("firefox", "webkit")

#: Every size a view is checked at, the desktop's first.
SIZES = {"desktop": (browser.WIDTH, browser.HEIGHT), **browser.NARROW_SIZES}


@pytest.fixture(scope="module", name="elsewhere", params=BROWSERS)
def elsewhere_fixture(
    request: pytest.FixtureRequest, playwright: object, app: backend.Backend, run: runs.Run
) -> Iterator[browser.Dashboard]:
    """A tab in another browser, signed in, for this journey alone."""
    launched = getattr(playwright, request.param).launch()
    try:
        context = launched.new_context(viewport={"width": browser.WIDTH, "height": browser.HEIGHT})
        yield browser.Dashboard(page=context.new_page(), base_url=app.url, context=context).sign_in(
            run.api_key
        )
    finally:
        launched.close()


def test_every_view_passes_at_every_size(elsewhere: browser.Dashboard) -> None:
    # Every view at every size before failing, so one run reports them all.
    found: dict[str, list[str]] = {}
    for size, (width, height) in SIZES.items():
        elsewhere.at_size(width, height)
        for view in browser.VIEWS:
            found[f"{size} {view}"] = elsewhere.show(view).accessibility_findings()
    elsewhere.at_desktop_size()

    assert not any(found.values()), "\n".join(
        f"{where}: {line}" for where, lines in found.items() for line in lines
    )


def _program_findings(tab: browser.Dashboard) -> dict[str, list[str]]:
    """What fails on an agent's history in the Code view, at every size.

    The Code view's list is one of the views; an agent's history, with controls
    of its own, opens only from it, and only once some agent has a program.
    """
    found: dict[str, list[str]] = {}
    for size, (width, height) in SIZES.items():
        tab.at_size(width, height)
        found[size] = tab.show_a_program().accessibility_findings()
    tab.at_desktop_size()
    return found


def _report(found: dict[str, list[str]]) -> str:
    return "\n".join(f"{where}: {line}" for where, lines in found.items() for line in lines)


def test_an_agents_program_passes_at_every_size(elsewhere: browser.Dashboard) -> None:
    found = _program_findings(elsewhere)

    assert not any(found.values()), _report(found)


def test_an_agents_program_passes_in_chromium_too(dashboard: browser.Dashboard) -> None:
    # Journey 1 checks Chromium's views before any agent has a program; by now
    # the journeys have left generated agents behind.
    found = _program_findings(dashboard)

    assert not any(found.values()), _report(found)


def test_every_view_shows_where_keyboard_focus_is(elsewhere: browser.Dashboard) -> None:
    walked = {view: elsewhere.show(view).tab_stops() for view in browser.VIEWS}

    assert all(walked.values()), walked
    unmarked = [
        f"{view}: {what}" for view, stops in walked.items() for what, shown in stops if not shown
    ]
    assert not unmarked, "focus does not show on:\n" + "\n".join(unmarked)


def test_the_page_reported_nothing_wrong(elsewhere: browser.Dashboard) -> None:
    elsewhere.note_toasts()

    assert not elsewhere.page_errors, elsewhere.page_errors
    assert not elsewhere.error_toasts, elsewhere.error_toasts
