import json
import uuid

import pytest
from pydantic import ValidationError

from app.agents.registry import UnknownAgent, all_agents, get_agent
from app.agents.runtime import _parse
from app.orchestration.campaign import check_services
from app.schemas.contracts import AgentResponse, ContractError, validate_input, validate_output

ID = str(uuid.uuid4())
PROFILE = {
    "industries": ["Retail"],
    "geographies": ["India"],
    "minEmployees": 10,
    "maxEmployees": 500,
    "technologies": [],
    "businessChallenges": [],
    "buyingSignalTypes": ["HIRING"],
    "exclusions": [],
}
ORCHESTRATOR_INPUT = {
    "objective": "Find retail leads",
    "approvedIcpId": ID,
    "capabilityVersionId": ID,
    "maxCompanies": 5,
    "enabledOptionalAgents": [],
    "remainingToolCalls": 200,
    "remainingSeconds": 900,
}


def test_registry_has_all_agents_with_the_specified_priorities():
    agents = all_agents()
    assert sorted(agents) == [f"AG-{n:03}" for n in range(1, 16)]
    p0 = {c for c, a in agents.items() if a.priority == "P0"}
    assert p0 == {f"AG-{n:03}" for n in (1, 2, 4, 5, 6, 8, 9, 11)}
    assert agents["AG-001"].max_tools == frozenset()
    assert agents["AG-009"].max_tools == {"calculate_opportunity_score"}


def test_every_prompt_starts_with_the_common_rules():
    for agent in all_agents().values():
        assert agent.system_prompt.startswith("You are a specialist within ENO-ONDU")
        assert len(agent.system_prompt.splitlines()) > 17


def test_unknown_agent_is_refused():
    with pytest.raises(UnknownAgent):
        get_agent("AG-099")


@pytest.mark.parametrize("code", [f"AG-{n:03}" for n in range(1, 16)])
def test_every_agent_contract_refuses_unknown_and_missing_fields(code):
    for check in (validate_input, validate_output):
        with pytest.raises(ContractError) as error:
            check(code, {"surprise": 1})
        assert {"fails additionalProperties", "fails required"} <= {
            d["reason"].split(":")[0] for d in error.value.details
        }


def test_valid_input_becomes_a_typed_model():
    model = validate_input("AG-001", ORCHESTRATOR_INPUT)
    assert str(model.approved_icp_id) == ID


@pytest.mark.parametrize(
    "change", [{"approvedIcpId": "not-a-uuid"}, {"maxCompanies": -1}, {"maxCompanies": "5"}, {"objective": ""}]
)
def test_malformed_values_are_not_coerced(change):
    with pytest.raises(ContractError) as error:
        validate_input("AG-001", ORCHESTRATOR_INPUT | change)
    assert error.value.code == "VALIDATION_ERROR"


def test_bad_date_is_refused():
    payload = {"companyId": ID, "domain": "a.invalid", "objective": "x", "asOf": "yesterday"}
    with pytest.raises(ContractError):
        validate_input("AG-005", payload)


def test_customer_profile_minimum_cannot_exceed_maximum():
    output = {"profile": PROFILE | {"minEmployees": 900}, "rationale": "r", "clarifications": []}
    with pytest.raises(ContractError) as error:
        validate_output("AG-003", output)
    assert error.value.code == "INVALID_OUTPUT"


def _response(**change):
    base = {
        "requestId": ID,
        "executionId": ID,
        "taskId": ID,
        "agentId": "AG-001",
        "status": "COMPLETED",
        "output": {},
        "evidenceIds": [],
        "confidence": None,
        "warnings": [],
        "errors": [],
        "nextActions": [],
        "metrics": {
            "executionTimeMs": 1,
            "inputTokens": None,
            "outputTokens": None,
            "toolCalls": 0,
            "estimatedCostUsd": None,
        },
    }
    return AgentResponse.model_validate(base | change)


def test_response_status_must_match_its_content():
    error = {"code": "TIMEOUT", "message": "late", "retryable": True}
    assert _response().status == "COMPLETED"
    assert _response(status="FAILED", output=None, errors=[error]).status == "FAILED"
    for bad in (
        {"output": None},
        {"status": "PARTIAL"},
        {"status": "FAILED", "errors": [error]},
        {"status": "FAILED", "output": None},
        {"agentId": "AG-016"},
        {"extra": 1},
    ):
        with pytest.raises(ValidationError):
            _response(**bad)


def test_a_date_without_a_time_is_refused_with_the_wanted_format():
    signal = {
        "companyId": ID,
        "signalType": "HIRING",
        "title": "Hiring",
        "description": "Hiring engineers",
        "eventDate": None,
        "publishedAt": "2025-02-10",
        "evidenceIds": [ID],
        "strength": 50,
        "confidence": 0.5,
        "potentialBusinessNeed": None,
    }
    with pytest.raises(ContractError) as error:
        validate_output("AG-006", {"signals": [signal]})
    problem = next(d for d in error.value.details if d["field"] == "$.signals[0].publishedAt")
    assert problem["reason"].endswith("not a valid date-time, write 2025-02-10T00:00:00Z")


def test_an_empty_service_list_is_refused_when_services_are_approved():
    empty = {"capabilities": [], "gaps": []}
    assert "get_capability_profile" in check_services(empty, {ID})[0]
    assert check_services(empty, set()) == []
    assert check_services({"capabilities": [{"serviceId": "other"}]}, {ID}) == ["Service other is not approved"]


def test_an_answer_inside_a_copy_of_the_schema_is_unwrapped():
    empty = {"capabilities": [], "gaps": []}
    wrapped = json.dumps({"type": "object", "properties": empty})
    assert _parse("AG-002", wrapped, set(), None) == (empty, [])
