"""The fixed order of agents. AG-001 may explain and tighten the plan, never change the order."""

from typing import Any

from pydantic import BaseModel

# Agent -> agents that must finish first (specification section 6.1).
STAGES: dict[str, frozenset[str]] = {
    "AG-002": frozenset(),
    "AG-004": frozenset({"AG-002"}),
    "AG-005": frozenset({"AG-004"}),
    "AG-006": frozenset({"AG-004"}),
    "AG-011": frozenset({"AG-005", "AG-006"}),
    "AG-008": frozenset({"AG-011"}),
    "AG-009": frozenset({"AG-008"}),
}


# Optional agents run between matching and scoring. Scoring waits for contacts, because they are one of its factors.
OPTIONAL: dict[str, frozenset[str]] = {"AG-007": frozenset({"AG-008"}), "AG-010": frozenset({"AG-008"})}


def stages(enabled: list[str]) -> dict[str, frozenset[str]]:
    order = STAGES | {code: OPTIONAL[code] for code in enabled}
    if "AG-007" in enabled:
        order["AG-009"] = order["AG-009"] | {"AG-007"}
    return order


class Plan(BaseModel):
    max_companies: int
    warning: str | None = None


def check_plan(output: dict[str, Any], limit: int, enabled: list[str]) -> list[str]:
    planned, order = output["stages"], stages(enabled)
    problems = []
    names = [s["agentId"] for s in planned]
    if sorted(names) != sorted(order):
        problems.append(f"stages must be exactly {', '.join(order)}, once each")
    for stage in planned:
        needed = order.get(stage["agentId"])
        # Exact match with a graph that has no cycle also rules out cycles in the answer.
        if needed is not None and set(stage["dependsOn"]) != needed:
            problems.append(f"{stage['agentId']} must depend on {sorted(needed)}")
    if output["maxCompanies"] > limit:
        problems.append(f"maxCompanies must be at most {limit}")
    return problems


def plan_from(output: dict[str, Any] | None, limit: int, enabled: list[str]) -> Plan:
    if output is None or check_plan(output, limit, enabled):
        return Plan(max_companies=limit, warning="The plan was not usable, so the fixed order is used")
    return Plan(max_companies=output["maxCompanies"])
