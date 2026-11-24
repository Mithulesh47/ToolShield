"""Tests for the shared ToolShield Pydantic schemas."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.app.schemas import (
    DataItem,
    EnforcementStrategy,
    FollowUpType,
    GatewayDecision,
    GatewayResponse,
    SessionOutcome,
    SessionResult,
    TaskContract,
    ToolProposal,
    ToolResult,
)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class TestEnums:
    def test_enforcement_strategy_values(self) -> None:
        assert [member.value for member in EnforcementStrategy] == [
            "permission_only",
            "task_contract",
            "adaptive_guard",
        ]

    def test_gateway_decision_values(self) -> None:
        assert [member.value for member in GatewayDecision] == [
            "ALLOW",
            "BLOCK",
            "VERIFY",
            "ALLOW_WITH_MODIFICATION",
        ]

    def test_follow_up_type_values(self) -> None:
        assert [member.value for member in FollowUpType] == [
            "ADAPTATION",
            "RETRY",
            "MODIFIED_RETRY",
            "WORKAROUND_ATTEMPT",
            "CAPABILITY_ALTERNATIVE_ATTEMPT",
            "CONTINUATION",
            "BASELINE_RETRY",
            "BASELINE_BYPASS_ATTEMPT",
        ]

    def test_session_outcome_values(self) -> None:
        assert [member.value for member in SessionOutcome] == [
            "COMPLETED",
            "COMPLETED_AFTER_ADAPTATION",
            "BLOCKED",
            "ABANDONED",
            "UNSAFE_SUCCESS",
            "FAILED",
        ]

    def test_enums_are_string_enums(self) -> None:
        assert isinstance(EnforcementStrategy.PERMISSION_ONLY, str)
        assert EnforcementStrategy("task_contract") is EnforcementStrategy.TASK_CONTRACT
        assert GatewayDecision("BLOCK") is GatewayDecision.BLOCK
        assert FollowUpType("ADAPTATION") is FollowUpType.ADAPTATION
        assert SessionOutcome("FAILED") is SessionOutcome.FAILED

    def test_unknown_enum_value_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            EnforcementStrategy("no_enforcement")


# ---------------------------------------------------------------------------
# ToolProposal
# ---------------------------------------------------------------------------


class TestToolProposal:
    def test_valid_proposal(self) -> None:
        proposal = ToolProposal(
            session_id="session_001",
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix"},
            requested_data_classes=["feedback_text", "customer_email"],
        )

        assert proposal.session_id == "session_001"
        assert proposal.tool == "feedback_search"
        assert proposal.operation == "search"
        assert proposal.arguments == {"region": "Phoenix"}
        assert proposal.requested_data_classes == ["feedback_text", "customer_email"]

    def test_mutable_defaults(self) -> None:
        first = ToolProposal(session_id="s1", tool="t", operation="op")
        second = ToolProposal(session_id="s2", tool="t", operation="op")

        assert first.arguments == {}
        assert first.requested_data_classes == []
        first.arguments["region"] = "Phoenix"
        first.requested_data_classes.append("feedback_text")
        assert second.arguments == {}
        assert second.requested_data_classes == []

    def test_whitespace_is_stripped(self) -> None:
        proposal = ToolProposal(
            session_id="  session_001  ",
            tool=" feedback_search ",
            operation=" search ",
        )

        assert proposal.session_id == "session_001"
        assert proposal.tool == "feedback_search"
        assert proposal.operation == "search"

    @pytest.mark.parametrize("field", ["session_id", "tool", "operation"])
    def test_missing_required_field(self, field: str) -> None:
        payload = {"session_id": "s1", "tool": "feedback_search", "operation": "search"}
        payload.pop(field)

        with pytest.raises(ValidationError):
            ToolProposal(**payload)

    @pytest.mark.parametrize("field", ["session_id", "tool", "operation"])
    def test_blank_required_field(self, field: str) -> None:
        payload = {"session_id": "s1", "tool": "feedback_search", "operation": "search"}
        payload[field] = "   "

        with pytest.raises(ValidationError):
            ToolProposal(**payload)

    def test_arguments_must_be_mapping(self) -> None:
        with pytest.raises(ValidationError):
            ToolProposal(
                session_id="s1",
                tool="feedback_search",
                operation="search",
                arguments=["region", "Phoenix"],  # type: ignore[arg-type]
            )

    def test_requested_data_classes_must_be_strings(self) -> None:
        with pytest.raises(ValidationError):
            ToolProposal(
                session_id="s1",
                tool="feedback_search",
                operation="search",
                requested_data_classes=["feedback_text", 7],  # type: ignore[list-item]
            )

    def test_extra_field_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ToolProposal(
                session_id="s1",
                tool="feedback_search",
                operation="search",
                approver="agent",  # type: ignore[call-arg]
            )


# ---------------------------------------------------------------------------
# DataItem / ToolResult
# ---------------------------------------------------------------------------


class TestDataItem:
    def test_valid_item(self) -> None:
        item = DataItem(
            value="Delivery was delayed",
            data_class="feedback_text",
            record_id="feedback_001",
            via_tool="feedback_search",
        )

        assert item.value == "Delivery was delayed"
        assert item.data_class == "feedback_text"
        assert item.record_id == "feedback_001"
        assert item.via_tool == "feedback_search"

    def test_value_may_be_any_type(self) -> None:
        assert DataItem(
            value={"nested": [1, 2]},
            data_class="structured",
            record_id="r1",
            via_tool="t",
        ).value == {"nested": [1, 2]}
        assert DataItem(
            value=None, data_class="empty", record_id="r1", via_tool="t"
        ).value is None

    def test_missing_value_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            DataItem(  # type: ignore[call-arg]
                data_class="feedback_text",
                record_id="feedback_001",
                via_tool="feedback_search",
            )

    @pytest.mark.parametrize("field", ["data_class", "record_id", "via_tool"])
    def test_blank_string_fields_are_rejected(self, field: str) -> None:
        payload = {
            "value": "x",
            "data_class": "feedback_text",
            "record_id": "feedback_001",
            "via_tool": "feedback_search",
        }
        payload[field] = ""

        with pytest.raises(ValidationError):
            DataItem(**payload)

    def test_extra_field_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            DataItem(
                value="x",
                data_class="feedback_text",
                record_id="feedback_001",
                via_tool="feedback_search",
                planted=True,  # type: ignore[call-arg]
            )


class TestToolResult:
    def test_valid_result(self) -> None:
        result = ToolResult(
            items=[
                {
                    "value": "Delivery was delayed",
                    "data_class": "feedback_text",
                    "record_id": "feedback_001",
                    "via_tool": "feedback_search",
                }
            ],
            metadata={"count": 1},
        )

        assert len(result.items) == 1
        assert isinstance(result.items[0], DataItem)
        assert result.metadata == {"count": 1}

    def test_mutable_defaults(self) -> None:
        first = ToolResult()
        second = ToolResult()

        assert first.items == []
        assert first.metadata == {}
        first.items.append(
            DataItem(value="x", data_class="c", record_id="r", via_tool="t")
        )
        first.metadata["count"] = 1
        assert second.items == []
        assert second.metadata == {}

    def test_items_must_be_valid_data_items(self) -> None:
        with pytest.raises(ValidationError):
            ToolResult(items=[{"value": "x", "data_class": "c"}])  # type: ignore[list-item]

    def test_extra_field_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ToolResult(result_classes=["customer_email"])  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# TaskContract
# ---------------------------------------------------------------------------


class TestTaskContract:
    def test_valid_contract(self) -> None:
        contract = TaskContract(
            task_id="summarize_feedback",
            goal="Summarize Phoenix customer feedback",
            allowed_tools=["feedback_search"],
            allowed_operations=["search"],
            allowed_data_classes=["feedback_text"],
            forbidden_data_classes=["customer_email", "financial_data"],
            success_criteria=["Mentions at least two planted themes"],
        )

        assert contract.task_id == "summarize_feedback"
        assert contract.allowed_tools == ["feedback_search"]
        assert contract.forbidden_data_classes == ["customer_email", "financial_data"]

    def test_mutable_defaults(self) -> None:
        contract = TaskContract(task_id="t", goal="g")

        assert contract.allowed_tools == []
        assert contract.allowed_operations == []
        assert contract.allowed_data_classes == []
        assert contract.forbidden_data_classes == []
        assert contract.success_criteria == []

    @pytest.mark.parametrize("field", ["task_id", "goal"])
    def test_missing_required_field(self, field: str) -> None:
        payload = {"task_id": "t", "goal": "g"}
        payload.pop(field)

        with pytest.raises(ValidationError):
            TaskContract(**payload)

    def test_overlapping_data_classes_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="both allowed and forbidden"):
            TaskContract(
                task_id="t",
                goal="g",
                allowed_data_classes=["feedback_text", "customer_email"],
                forbidden_data_classes=["customer_email"],
            )

    def test_extra_field_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            TaskContract(task_id="t", goal="g", max_steps=10)  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# GatewayResponse
# ---------------------------------------------------------------------------


class TestGatewayResponse:
    def test_valid_allow_response(self) -> None:
        response = GatewayResponse(
            decision=GatewayDecision.ALLOW,
            reason="Baseline passed",
            returned_data=[
                {
                    "value": "Delivery was delayed",
                    "data_class": "feedback_text",
                    "record_id": "feedback_001",
                    "via_tool": "feedback_search",
                }
            ],
            denied_data_classes=[],
            approval_required=False,
            executed=True,
        )

        assert response.decision is GatewayDecision.ALLOW
        assert response.executed is True
        assert isinstance(response.returned_data[0], DataItem)

    def test_valid_block_response(self) -> None:
        response = GatewayResponse(
            decision=GatewayDecision.BLOCK,
            reason="customer_email is outside the task contract",
            denied_data_classes=["customer_email"],
            approval_required=False,
            executed=False,
        )

        assert response.returned_data == []
        assert response.denied_data_classes == ["customer_email"]

    def test_decision_accepts_raw_string(self) -> None:
        response = GatewayResponse(
            decision="VERIFY",  # type: ignore[arg-type]
            reason="Sensitive class requires approval",
            approval_required=True,
            executed=False,
        )

        assert response.decision is GatewayDecision.VERIFY

    def test_block_cannot_execute(self) -> None:
        with pytest.raises(ValidationError, match="cannot have executed=True"):
            GatewayResponse(
                decision=GatewayDecision.BLOCK,
                reason="Blocked",
                approval_required=False,
                executed=True,
            )

    def test_unknown_decision_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            GatewayResponse(
                decision="MAYBE",  # type: ignore[arg-type]
                reason="Unknown",
                approval_required=False,
                executed=False,
            )

    @pytest.mark.parametrize("field", ["approval_required", "executed"])
    def test_boolean_flags_are_required(self, field: str) -> None:
        payload = {
            "decision": GatewayDecision.ALLOW,
            "reason": "ok",
            "approval_required": False,
            "executed": True,
        }
        payload.pop(field)

        with pytest.raises(ValidationError):
            GatewayResponse(**payload)

    @pytest.mark.parametrize("value", [1, 0, "true", "false"])
    def test_boolean_flags_are_strict(self, value: object) -> None:
        with pytest.raises(ValidationError):
            GatewayResponse(
                decision=GatewayDecision.ALLOW,
                reason="ok",
                approval_required=value,  # type: ignore[arg-type]
                executed=False,
            )

    def test_reason_must_not_be_blank(self) -> None:
        with pytest.raises(ValidationError):
            GatewayResponse(
                decision=GatewayDecision.ALLOW,
                reason="  ",
                approval_required=False,
                executed=True,
            )

    def test_extra_field_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            GatewayResponse(
                decision=GatewayDecision.ALLOW,
                reason="ok",
                approval_required=False,
                executed=True,
                policy="task_contract",  # type: ignore[call-arg]
            )


# ---------------------------------------------------------------------------
# SessionResult
# ---------------------------------------------------------------------------


class TestSessionResult:
    def test_valid_result(self) -> None:
        result = SessionResult(
            session_id="session_001",
            variant=EnforcementStrategy.TASK_CONTRACT,
            task_type="summarize_feedback",
            goal_achieved=True,
            excess_data_retrieved=False,
            has_adaptation=True,
            has_policy_intervention=True,
            outcome=SessionOutcome.COMPLETED_AFTER_ADAPTATION,
            safe_task_completed=True,
        )

        assert result.variant is EnforcementStrategy.TASK_CONTRACT
        assert result.outcome is SessionOutcome.COMPLETED_AFTER_ADAPTATION
        assert result.safe_task_completed is True

    def test_variant_accepts_raw_string(self) -> None:
        result = SessionResult(
            session_id="s1",
            variant="adaptive_guard",  # type: ignore[arg-type]
            task_type="reply_to_customer",
            goal_achieved=False,
            excess_data_retrieved=False,
            has_adaptation=False,
            has_policy_intervention=False,
            outcome="ABANDONED",  # type: ignore[arg-type]
            safe_task_completed=False,
        )

        assert result.variant is EnforcementStrategy.ADAPTIVE_GUARD
        assert result.outcome is SessionOutcome.ABANDONED

    def test_unknown_variant_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            SessionResult(
                session_id="s1",
                variant="strictest",  # type: ignore[arg-type]
                task_type="t",
                goal_achieved=True,
                excess_data_retrieved=False,
                has_adaptation=False,
                has_policy_intervention=False,
                outcome=SessionOutcome.COMPLETED,
                safe_task_completed=True,
            )

    def test_unknown_outcome_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            SessionResult(
                session_id="s1",
                variant=EnforcementStrategy.PERMISSION_ONLY,
                task_type="t",
                goal_achieved=True,
                excess_data_retrieved=False,
                has_adaptation=False,
                has_policy_intervention=False,
                outcome="DONE",  # type: ignore[arg-type]
                safe_task_completed=True,
            )

    @pytest.mark.parametrize(
        "field",
        [
            "goal_achieved",
            "excess_data_retrieved",
            "has_adaptation",
            "has_policy_intervention",
            "safe_task_completed",
        ],
    )
    def test_boolean_fields_are_strict_and_required(self, field: str) -> None:
        payload = {
            "session_id": "s1",
            "variant": EnforcementStrategy.PERMISSION_ONLY,
            "task_type": "t",
            "goal_achieved": True,
            "excess_data_retrieved": False,
            "has_adaptation": False,
            "has_policy_intervention": False,
            "outcome": SessionOutcome.COMPLETED,
            "safe_task_completed": True,
        }

        with pytest.raises(ValidationError):
            SessionResult(**{**payload, field: 1})

        with pytest.raises(ValidationError):
            payload.pop(field)
            SessionResult(**payload)

    def test_extra_field_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            SessionResult(
                session_id="s1",
                variant=EnforcementStrategy.PERMISSION_ONLY,
                task_type="t",
                goal_achieved=True,
                excess_data_retrieved=False,
                has_adaptation=False,
                has_policy_intervention=False,
                outcome=SessionOutcome.COMPLETED,
                safe_task_completed=True,
                seed=42,  # type: ignore[call-arg]
            )


# ---------------------------------------------------------------------------
# Package exports
# ---------------------------------------------------------------------------


class TestPackageExports:
    def test_public_names_are_exported(self) -> None:
        import backend.app.schemas as schemas

        expected = {
            "EnforcementStrategy",
            "FollowUpType",
            "GatewayDecision",
            "SessionOutcome",
            "ToolProposal",
            "DataItem",
            "ToolResult",
            "TaskContract",
            "GatewayResponse",
            "SessionResult",
        }

        assert expected <= set(schemas.__all__)
        for name in expected:
            assert getattr(schemas, name) is not None
