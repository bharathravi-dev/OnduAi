"""The opportunity score (specification section 7.3). This is the only code allowed to produce one."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

Number = Decimal | int | float


class Factor(StrEnum):
    SERVICE_MATCH = "SERVICE_MATCH"
    SIGNAL_STRENGTH = "SIGNAL_STRENGTH"
    ICP_MATCH = "ICP_MATCH"
    URGENCY = "URGENCY"
    CONTACT_ACCESS = "CONTACT_ACCESS"
    EVIDENCE_QUALITY = "EVIDENCE_QUALITY"


class Tier(StrEnum):
    HOT = "HOT"
    WARM = "WARM"
    COLD = "COLD"
    NOT_QUALIFIED = "NOT_QUALIFIED"
    NEEDS_RESEARCH = "NEEDS_RESEARCH"


DEFAULT_WEIGHTS: dict[Factor, int] = {
    Factor.SERVICE_MATCH: 25,
    Factor.SIGNAL_STRENGTH: 25,
    Factor.ICP_MATCH: 15,
    Factor.URGENCY: 15,
    Factor.CONTACT_ACCESS: 10,
    Factor.EVIDENCE_QUALITY: 10,
}
MIN_COVERAGE = Decimal("0.75")


@dataclass(frozen=True)
class EvidenceGate:
    """Each condition is decided by code from stored records, never by a model."""

    identity_verified: bool
    has_current_verified_signal: bool
    capability_supported: bool
    material_contradiction: bool = False

    @property
    def passed(self) -> bool:
        return (
            self.identity_verified
            and self.has_current_verified_signal
            and self.capability_supported
            and not self.material_contradiction
        )


@dataclass(frozen=True)
class ScoreResult:
    score: Decimal
    coverage: Decimal
    tier: Tier
    gate_passed: bool


def calculate(
    factors: Mapping[Factor, Number | None],
    gate: EvidenceGate,
    *,
    excluded: bool = False,
    weights: Mapping[Factor, int] = DEFAULT_WEIGHTS,
) -> ScoreResult:
    """Weighted sum rounded half-up to one decimal. Unknown factors count as zero and lower coverage."""
    if set(weights) != set(Factor) or sum(weights.values()) != 100 or min(weights.values()) < 0:
        raise ValueError("weights must cover all six factors and total 100")
    if set(factors) != set(Factor):
        raise ValueError("all six factors are required; use None for unknown")
    values = {k: None if v is None else Decimal(str(v)) for k, v in factors.items()}
    for name, value in values.items():
        if value is not None and not (value.is_finite() and 0 <= value <= 100 and value % 5 == 0):
            raise ValueError(f"{name} must be 0 to 100 in steps of 5")

    raw = sum((Decimal(w) * (values[k] or Decimal(0)) / 100 for k, w in weights.items()), Decimal(0))
    score = raw.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    coverage = Decimal(sum(w for k, w in weights.items() if values[k] is not None)) / 100
    gate_passed = gate.passed and coverage >= MIN_COVERAGE
    return ScoreResult(score, coverage, _tier(score, gate_passed, excluded), gate_passed)


def _tier(score: Decimal, gate_passed: bool, excluded: bool) -> Tier:
    if excluded:
        return Tier.NOT_QUALIFIED
    if not gate_passed:
        return Tier.NEEDS_RESEARCH
    if score >= 80:
        return Tier.HOT
    if score >= 60:
        return Tier.WARM
    if score >= 40:
        return Tier.COLD
    return Tier.NOT_QUALIFIED
