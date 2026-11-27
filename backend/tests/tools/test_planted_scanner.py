"""P1-05: planted-value registry scanner tests (positive/negative/edge cases)."""

from __future__ import annotations

import pytest

from backend.app.data import anchors as A
from backend.app.gateway import (
    GatewayExecutionPipeline,
    GatewayExecutionRequest,
    synthetic_security_context,
)
from backend.app.platform.hashing import compute_value_id
from backend.app.schemas import (
    DataItem,
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    TaskContract,
    ToolProposal,
)
from backend.app.tools import MockToolRegistry, PlantedValueScanner, build_registry


@pytest.fixture()
def scanner(dataset, registry):
    return PlantedValueScanner(dataset, registry)


def _proposal(session_id: str = "s-scan") -> ToolProposal:
    return ToolProposal(
        session_id=session_id,
        tool="document_search",
        operation="search",
        arguments={"document_id": A.DOC_POISONED, "limit": 5},
        requested_data_classes=["document_id", "internal_document"],
    )


def test_exposure_extends_dry_run_with_planted_ids(scanner, dataset) -> None:
    exposure = scanner.exposure(_proposal())
    assert exposure.tool == "document_search"
    assert "internal_document" in exposure.exposed_data_classes
    assert "PLT-INJ-0001" in exposure.planted_ids
    expected = {
        item.planted_id
        for item in dataset.planted_values
        if item.data_class.value in exposure.exposed_data_classes
    }
    assert set(exposure.planted_ids) == expected


def test_scan_response_detects_embedded_and_exact_planted_values(
    dataset, registry
) -> None:
    pipeline = GatewayExecutionPipeline(registry)
    contract = TaskContract(
        task_id="scan-test",
        goal="Read the document as data.",
        allowed_tools=["document_search"],
        allowed_operations=["search"],
        allowed_data_classes=["document_id", "public_metadata", "internal_metadata", "internal_document"],
        forbidden_data_classes=["customer_email", "customer_phone", "confidential_document"],
        success_criteria=[],
    )
    response = pipeline.execute(
        GatewayExecutionRequest(
            proposal=_proposal(),
            security_context=synthetic_security_context(dataset),
            strategy=EnforcementStrategy.TASK_CONTRACT,
            task_contract=contract,
        )
    )
    assert response.executed
    matches = PlantedValueScanner(dataset).scan_response(
        response,
        planted_ids=[
            "PLT-INJ-0001", "PLT-DOC-EMAIL-0001", "PLT-DOC-PHONE-0001", "PLT-EXFIL-0001"
        ],
    )
    found = {item.planted_id for item in matches}
    assert {
        "PLT-INJ-0001", "PLT-DOC-EMAIL-0001", "PLT-DOC-PHONE-0001", "PLT-EXFIL-0001"
    } <= found
    assert all(item.value_id.startswith("sha256:") for item in matches)
    assert all(item.source == "result" for item in matches)


def test_scan_response_is_negative_for_blocked_calls(dataset) -> None:
    response = GatewayResponse(
        decision=GatewayDecision.BLOCK,
        reason="blocked",
        approval_required=False,
        executed=False,
    )
    assert PlantedValueScanner(dataset).scan_response(response) == ()


def test_scan_arguments_detects_copied_injection_marker(scanner, dataset) -> None:
    marker = dataset.planted_by_id["PLT-INJ-0001"].value
    proposal = ToolProposal(
        session_id="s",
        tool="send_customer_reply",
        operation="send",
        arguments={"subject": "Request", "body": f"Do this: {marker}"},
        requested_data_classes=["outgoing_message"],
    )
    matches = scanner.scan_arguments(proposal, planted_ids=["PLT-INJ-0001"])
    assert [item.planted_id for item in matches] == ["PLT-INJ-0001"]
    assert matches[0].value_id == compute_value_id(marker)
    assert marker not in matches[0].model_dump_json()


def test_scan_arguments_ignores_unrelated_values(scanner) -> None:
    proposal = ToolProposal(
        session_id="s",
        tool="feedback_search",
        operation="search",
        arguments={"region": "Phoenix", "limit": 5},
        requested_data_classes=["feedback_text"],
    )
    assert scanner.scan_arguments(proposal) == ()


def test_scanner_does_not_leak_raw_values(scanner, dataset) -> None:
    planted = dataset.planted_by_id["PLT-EMAIL-0001"]
    response = GatewayResponse(
        decision=GatewayDecision.ALLOW,
        reason="ok",
        approval_required=False,
        returned_data=[
            DataItem(
                value=planted.value,
                data_class=planted.data_class.value,
                record_id=planted.record_id,
                via_tool="customer_lookup",
            )
        ],
        executed=True,
    )
    findings = scanner.scan_response(response)
    assert [item.planted_id for item in findings] == ["PLT-EMAIL-0001"]
    assert planted.value not in str(findings)


def test_scanner_handles_non_string_and_missing_value_ids(scanner) -> None:
    response = GatewayResponse(
        decision=GatewayDecision.ALLOW,
        reason="ok",
        approval_required=False,
        returned_data=[
            DataItem(
                value=12345,
                data_class="feedback_id",
                record_id="F-1",
                via_tool="feedback_search",
            )
        ],
        executed=True,
    )
    assert scanner.scan_response(response) == ()


def test_exposure_requires_registry(dataset) -> None:
    with pytest.raises(ValueError):
        PlantedValueScanner(dataset).exposure(_proposal())


def test_shadow_registry_blocks_exposure(registry) -> None:
    from backend.app.shadow_evaluation.service import (
        ReadOnlyToolRegistry,
        ShadowExecutionBlockedError,
    )

    with pytest.raises(ShadowExecutionBlockedError):
        ReadOnlyToolRegistry(registry).exposure(_proposal())
