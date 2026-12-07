# SPDX-License-Identifier: Apache-2.0
"""An install that has just started: it wants the key, and then shows what it runs."""

from harness import backend, browser, logs, waiting
from harness.probe import Rest
from harness.run import Run

#: What a server starts by itself, before anyone has asked for anything.
STARTED_BY_THE_SERVER = {"main", "monitor", "installer", "catalog"}


def test_a_browser_that_has_not_signed_in_is_asked_for_the_key(
    visitor: browser.Dashboard,
) -> None:
    visitor.page.goto(visitor.base_url, wait_until="domcontentloaded")

    assert visitor.page.url.endswith("/login")
    assert visitor.at_sign_in


def test_a_wrong_key_does_not_get_in(visitor: browser.Dashboard) -> None:
    visitor.page.goto(visitor.base_url, wait_until="domcontentloaded")
    visitor.submit_key("not-the-key")
    visitor.page.wait_for_load_state("domcontentloaded")

    assert visitor.at_sign_in
    assert "not" in visitor.page.inner_text("body").lower()


def test_the_api_answers_nobody_without_the_key(app: backend.Backend) -> None:
    stranger = Rest(app.url)

    assert stranger.raw("GET", "/api/actors").status == 401
    # The wrong key on the form above costs this address a moment, the right key included.
    waiting.until(
        lambda: app.rest.raw("GET", "/api/actors").status != 429,
        timeout=10,
        what="the wait after a wrong key to pass",
    )
    assert app.rest.raw("GET", "/api/actors").status == 200


def test_signed_in_the_dashboard_shows_what_the_server_runs(
    dashboard: browser.Dashboard, app: backend.Backend
) -> None:
    dashboard.show("overview")

    assert app.started_with >= STARTED_BY_THE_SERVER
    assert dashboard.card_names() == app.started_with


def test_home_assistants_agents_start_only_when_it_is_configured(app: backend.Backend) -> None:
    # This run configures no Home Assistant (the backend's environment empties
    # HA_URL and HA_TOKEN), so none of its agents has anything to talk to.
    assert not {name for name in app.started_with if name.startswith("home-assistant")}


def test_every_view_draws(dashboard: browser.Dashboard) -> None:
    for view in browser.VIEWS:
        dashboard.show(view)


def test_every_view_passes_axe(dashboard: browser.Dashboard) -> None:
    # Every view before failing, so one run reports them all.
    found = {view: dashboard.show(view).accessibility_findings() for view in browser.VIEWS}

    assert not any(found.values()), "\n".join(
        f"{view}: {line}" for view, lines in found.items() for line in lines
    )


# Every theme but the first, which the journey above runs in.
OTHER_THEMES = (
    "Graphite",
    "Black",
    "Contrast dark",
    "Cloud",
    "Porcelain",
    "Paper",
    "Contrast light",
)


def test_every_view_passes_axe_in_every_other_theme(dashboard: browser.Dashboard) -> None:
    # Colour contrast is where a theme can fail, and only a real browser judges it.
    # Every theme before failing, so one run reports them all.
    found: dict[str, list[str]] = {}
    try:
        for theme in OTHER_THEMES:
            dashboard.choose_theme(theme)
            for view in browser.VIEWS:
                found[f"{theme}, {view}"] = dashboard.show(view).accessibility_findings()
    finally:
        dashboard.choose_theme("Navy")

    assert not any(found.values()), "\n".join(
        f"{where}: {line}" for where, lines in found.items() for line in lines
    )


def test_every_view_passes_at_every_narrow_size(dashboard: browser.Dashboard) -> None:
    # A phone, a tablet, and the width WCAG's reflow asks for: the header gives
    # its views' words up and then moves views into More, and nothing may run
    # past the window. Firefox and WebKit are journey 22's.
    found: dict[str, list[str]] = {}
    for size, (width, height) in browser.NARROW_SIZES.items():
        dashboard.at_size(width, height)
        for view in browser.VIEWS:
            found[f"{size} {view}"] = dashboard.show(view).accessibility_findings()
    dashboard.at_desktop_size()

    assert not any(found.values()), "\n".join(
        f"{where}: {line}" for where, lines in found.items() for line in lines
    )


def test_every_view_shows_where_keyboard_focus_is(dashboard: browser.Dashboard) -> None:
    walked = {view: dashboard.show(view).tab_stops() for view in browser.VIEWS}

    assert all(walked.values()), walked
    unmarked = [
        f"{view}: {what}" for view, stops in walked.items() for what, shown in stops if not shown
    ]
    assert not unmarked, "focus does not show on:\n" + "\n".join(unmarked)


def test_an_agents_history_opens_from_its_card(dashboard: browser.Dashboard) -> None:
    # A fresh server has sampled nothing yet, or a minute at most: either the
    # panel says there is nothing in the window, or it draws what there is.
    # What it must not say is that there is no history to read.
    shown = dashboard.open_history("main")

    assert dashboard.history_title() == "main"
    assert "not available" not in shown, shown
    dashboard.assert_accessible("the history panel")
    dashboard.close_history()


def test_starting_wrote_none_of_its_secrets_down(app: backend.Backend, run: Run) -> None:
    for log in (app.console_log, app.app_log):
        logs.assert_no_secrets(log, run)
