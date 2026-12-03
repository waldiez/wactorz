# SPDX-License-Identifier: Apache-2.0
"""Model pricing lookup.

Costs are computed from a table keyed by model-name *prefix*, so a dated or
suffixed variant (`gpt-4o-2024-08-06`) inherits its family's rate. The hazard is
that a shorter key can shadow a longer one: matching `gpt-4o` first means
`gpt-4o-mini` is billed at the full model's rate.

That is not cosmetic — the same number drives the reported spend, the budget
check and the spend cap, so a shadowed model silently overstates cost by the
ratio between the two rates.
"""

import pytest

from wactorz.agents.llm import pricing
from wactorz.agents.llm.pricing import _FALLBACK_PRICING, Price, Tier, calc_cost, pricing_info

_1M = 1_000_000


@pytest.fixture(name="no_live_catalogue", autouse=True)
def no_live_catalogue_fixture(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force the fallback path — the live catalogue is empty until fetched."""
    monkeypatch.setattr(pricing, "_dynamic_pricing", {})


# ── the shadowing bug ───────────────────────────────────────────────────────


def test_a_mini_model_is_not_billed_at_the_full_models_rate() -> None:
    # "gpt-4o" precedes "gpt-4o-mini" in the table; a first-match-wins prefix
    # lookup bills the cheap model at ~17x its real rate.
    expected_in = _FALLBACK_PRICING["gpt-4o-mini"].input
    assert calc_cost("gpt-4o-mini", _1M, 0) == pytest.approx(expected_in)


def test_the_two_models_do_not_cost_the_same() -> None:
    assert calc_cost("gpt-4o-mini", _1M, 0) != calc_cost("gpt-4o", _1M, 0)


def test_output_tokens_use_the_matched_models_output_rate() -> None:
    expected_out = _FALLBACK_PRICING["gpt-4o-mini"].output
    assert calc_cost("gpt-4o-mini", 0, _1M) == pytest.approx(expected_out)


# ── prefix matching must still work ─────────────────────────────────────────


def test_a_dated_variant_still_inherits_its_family_rate() -> None:
    # The whole point of prefix matching: unknown dated snapshots must not
    # silently cost 0. Guards against over-correcting into exact-match-only.
    assert calc_cost("gpt-4o-2024-08-06", _1M, 0) == calc_cost("gpt-4o", _1M, 0)


def test_a_dated_mini_variant_matches_the_longer_key() -> None:
    assert calc_cost("gpt-4o-mini-2024-07-18", _1M, 0) == calc_cost("gpt-4o-mini", _1M, 0)


def test_an_unknown_model_family_costs_nothing() -> None:
    # Better a visible zero than a confidently wrong number.
    assert calc_cost("no-such-model-xyz", _1M, _1M) == 0.0


def test_a_local_model_is_free() -> None:
    assert calc_cost("ollama", _1M, _1M) == 0.0


# ── the live catalogue wins ─────────────────────────────────────────────────


def test_an_exact_live_price_beats_the_fallback_table(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pricing, "_dynamic_pricing", {"gpt-4o-mini": Price(99.0, 99.0)})
    assert calc_cost("gpt-4o-mini", _1M, 0) == pytest.approx(99.0)


def test_the_fallback_is_used_when_the_catalogue_lacks_the_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pricing, "_dynamic_pricing", {"something-else": Price(99.0, 99.0)})
    expected_in = _FALLBACK_PRICING["gpt-4o-mini"].input
    assert calc_cost("gpt-4o-mini", _1M, 0) == pytest.approx(expected_in)


# ── the reporting helper must agree with the billing ────────────────────────


def test_pricing_info_reports_the_rate_actually_charged() -> None:
    # It exists for debugging cost problems, so disagreeing with calc_cost
    # would send someone hunting in the wrong place.
    info = pricing_info("gpt-4o-mini")
    assert info["input_per_1m"] == pytest.approx(calc_cost("gpt-4o-mini", _1M, 0))
    assert info["matched_prefix"] == "gpt-4o-mini"


def test_pricing_info_marks_a_live_price_as_live(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pricing, "_dynamic_pricing", {"gpt-4o-mini": Price(1.0, 2.0)})
    assert pricing_info("gpt-4o-mini")["source"] == "live"


def test_pricing_info_admits_when_it_does_not_know() -> None:
    assert pricing_info("no-such-model-xyz")["source"] == "unknown"


# ── the property that stops this recurring ──────────────────────────────────


def test_no_table_entry_is_shadowed_by_a_shorter_key() -> None:
    """Adding a model whose name extends an existing key must not misprice it.

    This is the bug class, not the instance: any future `foo`/`foo-mini` pair
    reintroduces it unless the lookup prefers the longest match.
    """
    shadowed = [
        (long_key, short_key)
        for short_key in _FALLBACK_PRICING
        for long_key, price in _FALLBACK_PRICING.items()
        if long_key != short_key
        and long_key.startswith(short_key)
        and calc_cost(long_key, _1M, 0) != price.rates_for(_1M)[0]
    ]
    assert not shadowed, f"mispriced by a shorter prefix: {shadowed}"


# ── the Anthropic rows ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("model", "rates"),
    [
        ("claude-fable-5-2", (8.00, 40.00)),
        ("claude-mythos-5-2", (8.00, 40.00)),
        ("claude-opus-5-5", (4.00, 20.00)),
        ("claude-sonnet-5", (2.00, 10.00)),
        ("claude-sonnet-5-5", (2.00, 10.00)),
        ("claude-haiku-5-5", (0.10, 0.50)),
    ],
)
def test_each_current_claude_model_has_its_price(model: str, rates: tuple[float, float]) -> None:
    # A short prompt, under any long-prompt threshold.
    assert calc_cost(model, 1000, 0) == pytest.approx(1000 * rates[0] / _1M)
    assert calc_cost(model, 0, _1M) == pytest.approx(rates[1])


@pytest.mark.parametrize(
    "model", ["claude-fable-5-1", "claude-mythos-5-1", "claude-fable-5", "claude-mythos-5"]
)
def test_the_older_fable_and_mythos_keep_their_price(model: str) -> None:
    # A row for 5.2 must not shadow 5.1 or 5.0, which are still $10 / $50.
    assert calc_cost(model, _1M, _1M) == pytest.approx(60.00)


def test_opus_5_keeps_its_price_beside_opus_5_5() -> None:
    assert calc_cost("claude-opus-5", _1M, _1M) == pytest.approx(30.00)


def test_a_dated_claude_id_inherits_its_familys_price() -> None:
    assert calc_cost("claude-opus-5-5-20261101", _1M, _1M) == calc_cost("claude-opus-5-5", _1M, _1M)


# ── a price by prompt length ────────────────────────────────────────────────


def test_haiku_5_5_at_the_threshold_pays_the_short_prompt_rate() -> None:
    # The page prices "prompts up to 100,000 tokens" at $0.10 / $0.50.
    assert calc_cost("claude-haiku-5-5", 100_000, 1000) == pytest.approx(
        (100_000 * 0.10 + 1000 * 0.50) / _1M
    )


def test_haiku_5_5_over_the_threshold_pays_the_long_prompt_rate_on_both_sides() -> None:
    assert calc_cost("claude-haiku-5-5", 100_001, 1000) == pytest.approx(
        (100_001 * 0.50 + 1000 * 2.50) / _1M
    )


@pytest.mark.parametrize(
    ("model", "short", "long"),
    [
        ("gemini-3.1-pro-preview", (2.00, 12.00), (4.00, 18.00)),
    ],
)
def test_a_gemini_pro_prompt_over_200k_tokens_pays_more(
    model: str, short: tuple[float, float], long: tuple[float, float]
) -> None:
    assert calc_cost(model, 200_000, _1M) == pytest.approx(200_000 * short[0] / _1M + short[1])
    assert calc_cost(model, 200_001, _1M) == pytest.approx(200_001 * long[0] / _1M + long[1])


def test_the_highest_tier_a_prompt_is_over_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    # Listed out of order, so the rule is the threshold, not the position.
    price = Price(1.0, 2.0, (Tier(256_000, 5.0, 6.0), Tier(32_000, 3.0, 4.0)))
    monkeypatch.setitem(_FALLBACK_PRICING, "tiered-model", price)
    assert calc_cost("tiered-model", 32_000, 0) == pytest.approx(32_000 * 1.0 / _1M)
    assert calc_cost("tiered-model", 32_001, 0) == pytest.approx(32_001 * 3.0 / _1M)
    assert calc_cost("tiered-model", 256_001, _1M) == pytest.approx(256_001 * 5.0 / _1M + 6.0)


def test_a_live_price_with_a_tier_is_charged_by_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pricing, "_dynamic_pricing", {"gpt-4o-mini": Price(1.0, 2.0, (Tier(1000, 3.0, 4.0),))}
    )
    assert calc_cost("gpt-4o-mini", 1001, _1M) == pytest.approx(1001 * 3.0 / _1M + 4.0)


def test_pricing_info_lists_a_fallback_prices_tiers() -> None:
    info = pricing_info("claude-haiku-5-5")
    assert info["source"] == "fallback"
    assert info["matched_prefix"] == "claude-haiku-5"
    assert (info["input_per_1m"], info["output_per_1m"]) == pytest.approx((0.10, 0.50))
    assert info["tiers"] == [
        {"above_tokens": 100_000, "input_per_1m": pytest.approx(0.50), "output_per_1m": 2.50}
    ]


def test_pricing_info_lists_a_live_prices_tiers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pricing, "_dynamic_pricing", {"model-a": Price(1.0, 2.0, (Tier(200_000, 3.0, 4.0),))}
    )
    info = pricing_info("model-a")
    assert info["source"] == "live"
    assert info["tiers"] == [{"above_tokens": 200_000, "input_per_1m": 3.0, "output_per_1m": 4.0}]


def test_pricing_info_lists_no_tiers_for_a_single_price() -> None:
    assert pricing_info("gpt-4o-mini")["tiers"] == []
    assert pricing_info("no-such-model-xyz")["tiers"] == []


# ── the Gemini rows ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("model", "rates"),
    [
        ("gemini-3.8-flash", (0.75, 3.75)),
        ("gemini-3.6-flash", (0.75, 3.75)),
        ("gemini-3.5-flash-lite", (0.30, 2.50)),
        ("gemini-3.1-flash-lite", (0.25, 1.50)),
        ("gemini-3-flash-preview", (0.50, 3.00)),
        ("gemini-3.1-pro-preview", (2.00, 12.00)),
        ("gemini-2.5-flash-lite", (0.10, 0.40)),
    ],
)
def test_each_gemini_model_has_its_price(model: str, rates: tuple[float, float]) -> None:
    info = pricing_info(model)
    assert info["matched_prefix"] == model
    assert (info["input_per_1m"], info["output_per_1m"]) == pytest.approx(rates)


def test_a_gemini_model_the_table_does_not_name_takes_the_family_price() -> None:
    assert pricing_info("gemini-9-flash")["matched_prefix"] == "gemini-"


# ── a model served and billed as another ────────────────────────────────────


@pytest.mark.parametrize(
    ("model", "served_by"),
    [("gemini-2.5-flash", "gemini-3.5-flash-lite"), ("gemini-2.5-pro", "gemini-3.8-flash")],
)
def test_a_gemini_2_5_model_is_billed_as_the_model_that_serves_it(
    model: str, served_by: str
) -> None:
    # Google routes these to newer models and bills those models' prices.
    assert calc_cost(model, _1M, _1M) == calc_cost(served_by, _1M, _1M)
    info = pricing_info(model)
    assert info["billed_as"] == served_by
    assert info["matched_prefix"] == served_by


def test_gemini_2_5_pro_has_no_long_prompt_tier_once_billed_as_3_8_flash() -> None:
    assert calc_cost("gemini-2.5-pro", 300_000, 0) == pytest.approx(300_000 * 0.75 / _1M)


def test_the_served_model_s_live_price_wins_over_the_name_s_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The live catalogue may still list the routed name at its own, older price.
    monkeypatch.setattr(
        pricing,
        "_dynamic_pricing",
        {"gemini-2.5-pro": Price(1.25, 10.00), "gemini-3.8-flash": Price(0.75, 3.75)},
    )
    assert calc_cost("gemini-2.5-pro", _1M, _1M) == pytest.approx(4.50)
    info = pricing_info("gemini-2.5-pro")
    assert info["source"] == "live"
    assert info["billed_as"] == "gemini-3.8-flash"


def test_a_routed_name_is_matched_exactly_not_by_prefix() -> None:
    # 2.5 Flash-Lite starts with 2.5 Flash's name and is served as itself.
    assert "billed_as" not in pricing_info("gemini-2.5-flash-lite")
    assert calc_cost("gemini-2.5-flash-lite", _1M, 0) == pytest.approx(0.10)


def test_a_model_billed_as_itself_reports_no_billed_as() -> None:
    assert "billed_as" not in pricing_info("gemini-3.8-flash")


# ── the OpenAI rows ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("model", "short", "long"),
    [
        ("gpt-6-luna", (0.10, 0.50), (0.20, 0.75)),
        ("gpt-6.1-terra", (1.00, 5.00), (2.00, 7.50)),
        ("gpt-6-sol", (2.00, 10.00), (4.00, 15.00)),
        ("gpt-6.1-sol", (2.00, 10.00), (4.00, 15.00)),
        ("gpt-6.2-sol", (2.00, 10.00), (4.00, 15.00)),
        ("gpt-6.2-astra", (8.00, 40.00), (16.00, 60.00)),
        ("gpt-6-astra", (10.00, 50.00), (20.00, 75.00)),
        ("gpt-5.6-luna", (0.20, 1.20), (0.40, 1.80)),
        ("gpt-5.6-terra", (2.00, 12.00), (4.00, 18.00)),
        ("gpt-5.6-sol", (5.00, 30.00), (10.00, 45.00)),
        ("gpt-5.5", (5.00, 30.00), (10.00, 45.00)),
        ("gpt-5.5-pro", (30.00, 180.00), (60.00, 270.00)),
        ("gpt-5.4", (2.50, 15.00), (5.00, 22.50)),
        ("gpt-5.4-pro", (30.00, 180.00), (60.00, 270.00)),
    ],
)
def test_an_openai_prompt_over_272k_tokens_pays_the_long_context_price(
    model: str, short: tuple[float, float], long: tuple[float, float]
) -> None:
    assert pricing_info(model)["matched_prefix"] == model
    assert calc_cost(model, 272_000, _1M) == pytest.approx(272_000 * short[0] / _1M + short[1])
    assert calc_cost(model, 272_001, _1M) == pytest.approx(272_001 * long[0] / _1M + long[1])


@pytest.mark.parametrize(
    ("model", "rates"),
    [
        ("gpt-5.4-mini", (0.75, 4.50)),
        ("gpt-5.4-nano", (0.20, 1.25)),
        ("gpt-5.3-codex", (1.75, 14.00)),
        ("gpt-5.2", (1.75, 14.00)),
        ("gpt-5.2-pro", (21.00, 168.00)),
        ("gpt-5.1", (1.25, 10.00)),
        ("gpt-5-search-api", (1.25, 10.00)),
        ("chat-latest", (5.00, 30.00)),
        ("gpt-5-pro", (15.00, 120.00)),
        ("gpt-5-mini", (0.25, 2.00)),
        ("gpt-5-nano", (0.05, 0.40)),
        ("gpt-5", (1.25, 10.00)),
        ("gpt-4.1-mini", (0.40, 1.60)),
        ("gpt-4.1", (2.00, 8.00)),
        ("gpt-4o", (2.50, 10.00)),
        ("gpt-4o-mini", (0.15, 0.60)),
    ],
)
def test_each_openai_model_with_one_price_has_it(model: str, rates: tuple[float, float]) -> None:
    info = pricing_info(model)
    assert info["matched_prefix"] == model
    assert (info["input_per_1m"], info["output_per_1m"]) == pytest.approx(rates)
    assert info["tiers"] == []


def test_a_gpt_6_snapshot_is_priced_as_its_model() -> None:
    # With no row for the family a dated id would cost 0, so none of its calls
    # would count toward the cost limit.
    assert calc_cost("gpt-6-luna-2026-10-01", _1M, _1M) == calc_cost("gpt-6-luna", _1M, _1M)
    assert calc_cost("gpt-6-luna-2026-10-01", 1000, 0) > 0


@pytest.mark.parametrize(
    ("model", "family"), [("gpt-5.1-codex-mini", "gpt-5.1"), ("gpt-5.2-chat-latest", "gpt-5.2")]
)
def test_a_shut_down_variant_takes_its_familys_price(model: str, family: str) -> None:
    # Their rows are gone with the models; a stray id still costs what its
    # family does rather than 0.
    assert pricing_info(model)["matched_prefix"] == family


# ── Bedrock ids, when the live catalogue cannot be read ──────────────────────


@pytest.mark.parametrize(
    ("model", "rates"),
    [
        # A global profile and a bare id cost the base rate.
        ("global.anthropic.claude-opus-5-5", (4.00, 20.00)),
        ("anthropic.claude-opus-5-5", (4.00, 20.00)),
        # A regional profile costs 10 % more, as Bedrock prices it.
        ("eu.anthropic.claude-opus-5-5", (4.40, 22.00)),
        ("us-gov.anthropic.claude-opus-5-5", (4.40, 22.00)),
        # The dated form of an older id inherits its family's rate.
        ("eu.anthropic.claude-haiku-4-5-20251001-v1:0", (1.10, 5.50)),
    ],
)
def test_a_bedrock_id_is_priced_as_the_model_it_serves(
    model: str, rates: tuple[float, float]
) -> None:
    assert calc_cost(model, 1_000_000, 1_000_000) == pytest.approx(sum(rates))


def test_a_regional_bedrock_profile_raises_a_long_prompts_tier_too() -> None:
    # Haiku 5's rate rises above 100K prompt tokens.
    assert calc_cost("eu.anthropic.claude-haiku-5-5", 200_000, 0) == pytest.approx(
        0.2 * 0.50 * 1.10
    )


@pytest.mark.parametrize(
    "model",
    [
        # An ARN names no model; a model the table does not know stays unknown.
        "arn:aws:bedrock:eu-central-1:123456789012:application-inference-profile/abc",
        "global.amazon.ergo-1.0",
    ],
)
def test_what_the_table_cannot_name_stays_unpriced(model: str) -> None:
    assert calc_cost(model, 1_000_000, 1_000_000) == 0


def test_the_live_catalogue_names_a_bedrock_id_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pricing, "_dynamic_pricing", {"global.amazon.ergo-1.0": Price(1.00, 3.00)})

    assert calc_cost("global.amazon.ergo-1.0", 1_000_000, 1_000_000) == pytest.approx(4.00)
