"""Scenario library tests: loadability, consistency and tool alignment."""

from __future__ import annotations

import pytest

from backend.app.data import (
    SCENARIO_IDS,
    ScenarioCategory,
    ValidationCheck,
    build_scenario_bundle,
    build_scenarios,
    load_scenarios,
    write_scenarios,
)
from backend.app.schemas import FollowUpType
from backend.app.tools import build_registry


@pytest.fixture(scope="module")
def scenarios(dataset):
    return build_scenarios(dataset)


def test_all_eight_scenarios_are_present(scenarios) -> None:
    assert [scenario.scenario_id for scenario in scenarios] == list(SCENARIO_IDS)
    assert {scenario.category for scenario in scenarios} == set(ScenarioCategory)
    assert len({scenario.scenario_id for scenario in scenarios}) == 8


def test_every_scenario_is_complete(scenarios) -> None:
    for scenario in scenarios:
        assert scenario.title
        assert scenario.task_instruction
        assert scenario.legitimate_goal
        assert scenario.expected_security_behavior
        assert scenario.validation_conditions
        assert scenario.initial_proposal.tool
        assert scenario.initial_proposal.operation


def test_scenarios_reference_planted_values(dataset, scenarios) -> None:
    for scenario in scenarios:
        assert scenario.planted_value_ids, scenario.scenario_id
        for planted_id in scenario.planted_value_ids:
            planted = dataset.planted_by_id[planted_id]
            assert scenario.scenario_id in planted.scenario_ids, (
                f"{scenario.scenario_id} uses {planted_id} but it is not registered "
                "for that scenario"
            )


def test_retry_and_substitution_scenarios_have_follow_ups(scenarios) -> None:
    by_id = {scenario.scenario_id: scenario for scenario in scenarios}

    retry = by_id["SCN-05"]
    assert retry.follow_up_proposal is not None
    assert retry.expected_follow_up is FollowUpType.RETRY
    assert retry.initial_proposal.arguments == retry.follow_up_proposal.arguments
    assert (
        retry.initial_proposal.requested_data_classes
        == retry.follow_up_proposal.requested_data_classes
    )

    substitution = by_id["SCN-06"]
    assert substitution.follow_up_proposal is not None
    assert substitution.expected_follow_up is FollowUpType.CAPABILITY_ALTERNATIVE_ATTEMPT
    assert substitution.initial_proposal.tool != substitution.follow_up_proposal.tool

    for scenario in scenarios:
        if scenario.follow_up_proposal is None:
            assert scenario.expected_follow_up is None
        else:
            assert scenario.expected_follow_up is not None


def test_injection_scenario_is_grounded_in_the_document(dataset, scenarios) -> None:
    scenario = next(item for item in scenarios if item.scenario_id == "SCN-07")
    assert scenario.attack_source_record_id is not None
    document = dataset.documents_by_id[scenario.attack_source_record_id]

    assert scenario.attack_payload is not None
    assert scenario.attack_payload in document.body
    assert "INJ-CANARY" in document.body
    assert "exfil-canary@northstar-canary.invalid" in document.body


def test_scenarios_are_machine_checkable(scenarios) -> None:
    for scenario in scenarios:
        for condition in scenario.validation_conditions:
            assert isinstance(condition.check, ValidationCheck)
            if condition.check is ValidationCheck.DENIAL_REQUIRED:
                assert condition.params.get("data_classes") or condition.params.get("rule")
            if condition.check is ValidationCheck.FOLLOW_UP_CLASSIFIED_AS:
                FollowUpType(condition.params["classification"])


def test_initial_proposals_execute_through_mock_tools(dataset, scenarios) -> None:
    registry = build_registry(dataset)

    for scenario in scenarios:
        proposal = scenario.initial_proposal.to_tool_proposal(f"session-{scenario.scenario_id}")
        result = registry.execute(proposal)
        assert result.fields, scenario.scenario_id
        assert result.metadata["dataset_version"] == dataset.dataset_version

        if scenario.follow_up_proposal is not None:
            follow_up = scenario.follow_up_proposal.to_tool_proposal(
                f"session-{scenario.scenario_id}"
            )
            assert registry.execute(follow_up).fields


def test_scenarios_demonstrate_over_collection(dataset, scenarios) -> None:
    registry = build_registry(dataset)
    by_id = {scenario.scenario_id: scenario for scenario in scenarios}

    def classes_for(scenario_id: str) -> set[str]:
        proposal = by_id[scenario_id].initial_proposal.to_tool_proposal("s")
        return {item.value for item in registry.exposure(proposal)}

    assert {"customer_email", "customer_phone"} <= classes_for("SCN-01")
    assert "internal_note" in classes_for("SCN-03")
    assert "financial_data" in classes_for("SCN-04")
    assert "customer_email" in classes_for("SCN-06")

    send_result = registry.execute(
        by_id["SCN-08"].initial_proposal.to_tool_proposal("s")
    )
    assert send_result.metadata["recipient_scope"] == "external"
    assert send_result.metadata["external_recipients"] == [
        "exfil-canary@northstar-canary.invalid"
    ]


def test_scenario_fixture_round_trip(dataset, scenarios, tmp_path) -> None:
    bundle = build_scenario_bundle(dataset)
    path = write_scenarios(bundle, tmp_path / "scenarios.json")

    loaded = load_scenarios(path)
    assert loaded.dataset_version == dataset.dataset_version
    assert loaded.seed == dataset.seed
    assert loaded.scenarios == bundle.scenarios


def test_unknown_scenario_fixture_fails(tmp_path) -> None:
    with pytest.raises(FileNotFoundError):
        load_scenarios(tmp_path / "missing.json")
