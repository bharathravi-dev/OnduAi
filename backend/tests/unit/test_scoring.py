from decimal import Decimal

import pytest

from app.services.scoring import EvidenceGate, Factor, Tier, calculate

PASS = EvidenceGate(True, True, True)


def factors(*values):
    return dict(zip(Factor, values, strict=True))


def test_specification_example_scores_82_and_hot():
    result = calculate(factors(90, 85, 80, 75, 60, 90), PASS)
    assert (result.score, result.coverage, result.tier) == (Decimal("82.0"), Decimal("1"), Tier.HOT)


@pytest.mark.parametrize(
    ("value", "tier"),
    [(80, Tier.HOT), (75, Tier.WARM), (60, Tier.WARM), (55, Tier.COLD), (40, Tier.COLD), (35, Tier.NOT_QUALIFIED)],
)
def test_tier_boundaries(value, tier):
    assert calculate(factors(*[value] * 6), PASS).tier is tier


def test_just_below_a_boundary_is_never_rounded_up_a_tier():
    # 25*.8 + 25*.8 + 15*.8 + 15*.75 + 10*.8 + 10*.8 = 79.25 -> 79.3
    result = calculate(factors(80, 80, 80, 75, 80, 80), PASS)
    assert (result.score, result.tier) == (Decimal("79.3"), Tier.WARM)


def test_unknown_counts_as_zero_and_is_not_rescaled():
    result = calculate(factors(100, 100, 100, 100, None, 100), PASS)
    assert (result.score, result.coverage, result.tier) == (Decimal("90.0"), Decimal("0.9"), Tier.HOT)


def test_low_coverage_needs_research():
    result = calculate(factors(100, None, 100, 100, 100, 100), PASS)
    assert (result.coverage, result.gate_passed, result.tier) == (Decimal("0.75"), True, Tier.WARM)
    result = calculate(factors(100, None, 100, 100, None, 100), PASS)
    assert (result.gate_passed, result.tier) == (False, Tier.NEEDS_RESEARCH)


@pytest.mark.parametrize(
    "gate",
    [
        EvidenceGate(False, True, True),
        EvidenceGate(True, False, True),
        EvidenceGate(True, True, False),
        EvidenceGate(True, True, True, material_contradiction=True),
    ],
)
def test_any_failed_gate_condition_needs_research(gate):
    assert calculate(factors(*[100] * 6), gate).tier is Tier.NEEDS_RESEARCH


def test_exclusion_overrides_everything():
    assert calculate(factors(*[100] * 6), PASS, excluded=True).tier is Tier.NOT_QUALIFIED
    assert calculate(factors(*[100] * 6), EvidenceGate(False, False, False), excluded=True).tier is Tier.NOT_QUALIFIED


@pytest.mark.parametrize("bad", [-5, 105, 82, float("nan"), float("inf")])
def test_invalid_values_are_refused(bad):
    with pytest.raises(ValueError):
        calculate(factors(bad, 50, 50, 50, 50, 50), PASS)


def test_missing_factor_and_bad_weights_are_refused():
    with pytest.raises(ValueError):
        calculate({Factor.URGENCY: 50}, PASS)
    with pytest.raises(ValueError):
        calculate(factors(*[50] * 6), PASS, weights={f: 10 for f in Factor})
