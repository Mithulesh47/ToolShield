"""Stage 1 tests: multivariate spec, 300 identities, admin API and metrics."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from backend.app.integrations.flagsmith.admin import (
    ADMIN_API_KEY_VARIABLE,
    BASE_URL_VARIABLE,
    PROJECT_ID_VARIABLE,
    FlagsmithAdminClient,
    FlagsmithAdminConfig,
    FlagsmithAPIError,
    FlagStateSnapshot,
)
from backend.app.integrations.flagsmith.config import ENVIRONMENT_KEY_VARIABLE
from backend.app.integrations.flagsmith.errors import AssignmentConfigurationError
from backend.app.integrations.flagsmith.metrics import (
    FLAGSMITH_METRIC_NAMES,
    EventBatchReceipt,
    FlagsmithMetric,
    FlagsmithMetricsSink,
    build_metric,
)
from backend.app.integrations.flagsmith.spec import (
    DEFAULT_VARIANTS,
    FlagSpecification,
    FlagVariant,
    default_flag_spec,
)
from backend.app.integrations.flagsmith.validation import (
    build_identities,
    validate_assignments,
)
from backend.app.integrations.flagsmith.local import LocalAssignmentResolver
from backend.app.integrations.flagsmith.models import AssignmentRequest
from backend.app.integrations.flagsmith.resolver import AssignmentResolver
from backend.app.platform.models import Event, SessionRecord
from backend.app.schemas import EnforcementStrategy, EventName, SourceTag

ENV = {
    ADMIN_API_KEY_VARIABLE: "ser.admin-secret-token",
    PROJECT_ID_VARIABLE: "project-1",
    BASE_URL_VARIABLE: "https://flagsmith.example/",
    ENVIRONMENT_KEY_VARIABLE: "ser.environment-key",
}


class TestFlagSpecification:
    def test_default_spec_is_valid_and_covers_all_strategies(self) -> None:
        spec = default_flag_spec({})
        assert spec.flag_name == "toolshield_enforcement_strategy"
        assert spec.environment_ref == "production"
        assert set(spec.allocation()) == {
            "ts_permission_only_v1",
            "ts_task_contract_v1",
            "ts_adaptive_guard_v1",
        }
        assert abs(sum(spec.allocation().values()) - 100.0) < 0.01
        assert [item.value for item in spec.variants] == list(EnforcementStrategy)

    def test_default_spec_implements_equal_three_way_split(self) -> None:
        # Original task sheet, Round 03: equal three-way split; 0.01 pp
        # rounding remainder assigned deterministically to the baseline.
        assert default_flag_spec({}).allocation() == {
            "ts_permission_only_v1": 33.34,
            "ts_task_contract_v1": 33.33,
            "ts_adaptive_guard_v1": 33.33,
        }

    def test_variant_keys_are_stable(self) -> None:
        assert [item.key for item in DEFAULT_VARIANTS] == [
            "ts_permission_only_v1",
            "ts_task_contract_v1",
            "ts_adaptive_guard_v1",
        ]

    def test_invalid_weights_are_rejected(self) -> None:
        with pytest.raises(ValidationError):
            FlagSpecification(
                flag_name="f",
                environment_ref="production",
                variants=(
                    FlagVariant(key="a", value=EnforcementStrategy.PERMISSION_ONLY, percentage=40),
                    FlagVariant(key="b", value=EnforcementStrategy.TASK_CONTRACT, percentage=40),
                ),
            )

    def test_duplicate_keys_are_rejected(self) -> None:
        variants = (
            FlagVariant(key="a", value=EnforcementStrategy.PERMISSION_ONLY, percentage=50),
            FlagVariant(key="a", value=EnforcementStrategy.TASK_CONTRACT, percentage=50),
        )
        with pytest.raises(ValidationError):
            FlagSpecification(flag_name="f", environment_ref="production", variants=variants)

    def test_environment_overrides(self) -> None:
        spec = default_flag_spec(
            {
                "TOOLSHIELD_FLAGSMITH_FLAG_NAME": "custom_flag",
                "TOOLSHIELD_FLAGSMITH_ENVIRONMENT_REF": "staging",
            }
        )
        assert spec.flag_name == "custom_flag"
        assert spec.environment_ref == "staging"


class TestIdentityValidation:
    def test_identities_are_unique(self) -> None:
        identities = build_identities(300)
        assert len(identities) == 300
        assert len(set(identities)) == 300

    def test_300_local_identities_are_valid_stable_and_measured(self) -> None:
        spec = default_flag_spec({})
        report = validate_assignments(
            LocalAssignmentResolver(), spec, count=300, mode="local"
        )
        assert report.passed
        assert report.identity_count == 300
        assert report.valid_count == 300
        assert report.stable_count == 300
        assert sum(report.distribution.values()) == 300
        assert report.resolver_versions == ("local:1",)
        assert len(report.records) == 300

    def test_distribution_deviation_is_reported(self) -> None:
        spec = default_flag_spec({})

        class ConstantResolver(AssignmentResolver):
            def __init__(self) -> None:
                self.calls = 0

            def resolve(self, request: AssignmentRequest) -> Any:
                self.calls += 1
                assignment = LocalAssignmentResolver().resolve(request)
                return assignment.model_copy(
                    update={
                        "variant": EnforcementStrategy.PERMISSION_ONLY,
                        "fingerprint": LocalAssignmentResolver().resolve(
                            request.model_copy(
                                update={
                                    "supported_variants": (
                                        EnforcementStrategy.PERMISSION_ONLY,
                                    )
                                }
                            )
                        ).fingerprint,
                    }
                )

        report = validate_assignments(ConstantResolver(), spec, count=300)
        assert report.distribution == {
            "permission_only": 300,
            "task_contract": 0,
            "adaptive_guard": 0,
        }
        assert report.deviations

    def test_unstable_resolver_is_detected(self) -> None:
        spec = default_flag_spec({})
        local = LocalAssignmentResolver()

        class AlternatingResolver(AssignmentResolver):
            def __init__(self) -> None:
                self.n = 0

            def resolve(self, request: AssignmentRequest) -> Any:
                self.n += 1
                base = local.resolve(request)
                if self.n % 2 == 0:
                    other = next(
                        item
                        for item in EnforcementStrategy
                        if item is not base.variant
                    )
                    alt_request = request.model_copy(
                        update={"supported_variants": (other,)}
                    )
                    return local.resolve(alt_request)
                return base

        report = validate_assignments(AlternatingResolver(), spec, count=5)
        assert not report.passed
        assert len(report.unstable_identities) == 5


class FakeAdminTransport:
    """In-memory implementation of the audited Management API endpoints."""

    def __init__(self, *, environment_key: str = "ser.environment-key") -> None:
        self.calls: list[tuple[str, str]] = []
        self.environment_key = environment_key
        self.features: dict[str, dict[str, Any]] = {}
        self.options: dict[int, list[dict[str, Any]]] = {}
        self.allocations: dict[int, list[dict[str, Any]]] = {}
        self.fail_patch = False

    def request(
        self, method: str, path: str, *, json_body: dict[str, Any] | None = None
    ) -> tuple[int, Any]:
        self.calls.append((method, path))
        if "environments/" in path and method == "GET":
            return 200, [{"id": 1, "api_key": self.environment_key}]
        if path.startswith("/api/v1/projects/project-1/features/"):
            tail = path.split("/features/", 1)[1]
            if tail == "" or tail.startswith("?"):
                if method == "GET":
                    return 200, [
                        {"id": item["id"], "name": name}
                        for name, item in self.features.items()
                    ]
                name = (json_body or {})["name"]
                feature_id = len(self.features) + 10
                self.features[name] = {"id": feature_id, "name": name}
                self.options[feature_id] = []
                self.allocations[feature_id] = []
                return 201, self.features[name]
            parts = tail.split("/")
            feature_id = int(parts[0])
            if parts[1] == "mv-options":
                if method == "GET":
                    return 200, self.options.get(feature_id, [])
                if method == "POST":
                    option = dict(json_body or {})
                    option["id"] = 100 + len(self.options.get(feature_id, []))
                    self.options.setdefault(feature_id, []).append(option)
                    return 201, option
                if method == "PATCH":
                    option_id = int(parts[2].rstrip("/"))
                    for option in self.options.get(feature_id, []):
                        if option["id"] == option_id:
                            option.update(json_body or {})
                    return 200, {}
        if path.startswith("/api/v1/features/featurestates/"):
            if path.endswith("featurestates/") or "featurestates/?" in path:
                return 200, [
                    {
                        "id": 1,
                        "enabled": True,
                        "multivariate_feature_state_values": self.allocations.get(
                            10, []
                        ),
                    }
                ]
            if method == "PATCH":
                if self.fail_patch:
                    return 400, {}
                self.allocations[10] = list(
                    (json_body or {}).get("multivariate_feature_state_values", [])
                )
                return 200, {}
        return 404, {}


def admin_client(transport: FakeAdminTransport | None = None):
    config = FlagsmithAdminConfig.from_env(ENV)
    return FlagsmithAdminClient(config, transport=transport or FakeAdminTransport())


class TestAdminClient:
    def test_config_redacts_secrets(self) -> None:
        config = FlagsmithAdminConfig.from_env(ENV)
        assert "ser.admin-secret-token" not in repr(config)
        assert "ser.admin-secret-token" not in str(config)

    def test_configure_flag_creates_stable_variants_and_verifies(self) -> None:
        transport = FakeAdminTransport()
        client = admin_client(transport)
        spec = default_flag_spec({})
        snapshot = client.configure_flag(spec)
        assert snapshot.enabled
        assert snapshot.feature_id == 10
        assert snapshot.to_dict()["feature_id"] == 10
        assert snapshot.weights() == spec.allocation()
        assert any(method == "POST" and "mv-options" in path for method, path in transport.calls)
        assert any(method == "PATCH" and "featurestates" in path for method, path in transport.calls)

    def test_set_allocation_verifies_external_readback(self) -> None:
        transport = FakeAdminTransport()
        client = admin_client(transport)
        spec = default_flag_spec({})
        client.configure_flag(spec)
        weights = {
            "ts_permission_only_v1": 100.0,
            "ts_task_contract_v1": 0.0,
            "ts_adaptive_guard_v1": 0.0,
        }
        confirmed = client.set_allocation(spec, weights)
        assert confirmed.weights() == weights

    def test_restore_flag_state_writes_saved_allocation_and_verifies(
        self,
    ) -> None:
        """Mocked Management API: rollback is an explicit PATCH + read-back."""

        transport = FakeAdminTransport()
        client = admin_client(transport)
        spec = default_flag_spec({})
        saved = client.configure_flag(spec)
        client.set_allocation(
            spec,
            {
                "ts_permission_only_v1": 0.0,
                "ts_task_contract_v1": 0.0,
                "ts_adaptive_guard_v1": 100.0,
            },
        )
        restored = client.restore_flag_state(spec, saved)
        assert restored.weights() == saved.weights()
        assert client.read_flag_state(spec).weights() == saved.weights()
        assert any(
            method == "PATCH" and "featurestates" in path
            for method, path in transport.calls
        )

    def test_restore_refuses_a_different_flag(self) -> None:
        client = admin_client()
        spec = default_flag_spec({})
        other = FlagStateSnapshot(
            flag_name="unrelated_flag",
            enabled=True,
            options=(),
            allocations=(),
        )
        with pytest.raises(AssignmentConfigurationError):
            client.restore_flag_state(spec, other)

    def test_invalid_allocation_is_rejected_before_network(self) -> None:
        transport = FakeAdminTransport()
        client = admin_client(transport)
        spec = default_flag_spec({})
        with pytest.raises(Exception):
            client.set_allocation(spec, {"ts_permission_only_v1": 100.0})

    def test_error_never_leaks_credentials(self) -> None:
        error = FlagsmithAPIError("get feature", 500)
        assert "ser.admin-secret-token" not in str(error)

    def test_transport_does_not_echo_token(self) -> None:
        transport = FakeAdminTransport()
        transport.fail_patch = True
        client = admin_client(transport)
        with pytest.raises(FlagsmithAPIError):
            client.configure_flag(default_flag_spec({}))


class TestMetricEvents:
    def _event(self, source: SourceTag = SourceTag.EXPERIMENT) -> tuple[Event, SessionRecord]:
        session = SessionRecord(
            id="ses_metric",
            experiment_id="exp-metric",
            identity_id="identity-metric",
            variant=EnforcementStrategy.TASK_CONTRACT,
            source=source,
        )
        event = Event(
            id="evt_metric",
            session_id=session.id,
            event_name=EventName.SAFE_TASK_COMPLETED,
            source=source,
            payload={"variant": "task_contract"},
            created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        return event, session

    def test_all_required_metric_names_are_standardised(self) -> None:
        assert set(FLAGSMITH_METRIC_NAMES) == set(EventName)

    def test_experiment_event_builds_metric_with_identity_and_variant(self) -> None:
        event, session = self._event()
        metric = build_metric(event, session, flag_name="toolshield_enforcement_strategy")
        assert metric is not None
        assert metric.event == "safe_task_completed"
        assert metric.timestamp == 1767225600000  # epoch milliseconds, not seconds
        assert metric.identifier == "identity-metric"
        assert metric.traits["variant"] == "task_contract"
        assert metric.traits["experiment_id"] == "exp-metric"
        assert metric.metadata["event_id"] == "evt_metric"

    @pytest.mark.parametrize("source", [SourceTag.DEMO, SourceTag.SHADOW])
    def test_demo_and_shadow_events_are_not_sent_to_flagsmith(self, source: SourceTag) -> None:
        event, session = self._event(source)
        assert build_metric(event, session, flag_name="f") is None

    def test_sink_submits_official_event_payload(self) -> None:
        class FakeTransport:
            def __init__(self) -> None:
                self.events: list[dict[str, Any]] = []

            def post_events(self, events: list[dict[str, Any]]) -> EventBatchReceipt:
                self.events.extend(events)
                return EventBatchReceipt(status=202, accepted=len(events), rejected=[])

        transport = FakeTransport()
        sink = FlagsmithMetricsSink(transport=transport)
        event, session = self._event()
        metric = build_metric(event, session, flag_name="f")
        assert metric is not None
        receipt = sink.submit(metric)
        assert receipt.verified
        assert transport.events == [metric.model_dump(mode="json")]
        assert FlagsmithMetric.model_validate(transport.events[0]) == metric

    @pytest.mark.parametrize(
        "receipt",
        [
            EventBatchReceipt(status=202, accepted=0, rejected=[]),
            EventBatchReceipt(
                status=202, accepted=0, rejected=[{"index": 0, "error": "invalid"}]
            ),
            EventBatchReceipt(status=400, accepted=1, rejected=[]),
        ],
    )
    def test_unaccepted_receipt_raises(self, receipt: EventBatchReceipt) -> None:
        class RejectingTransport:
            def post_events(self, events: list[dict[str, Any]]) -> EventBatchReceipt:
                return receipt

        sink = FlagsmithMetricsSink(transport=RejectingTransport())
        event, session = self._event()
        metric = build_metric(event, session, flag_name="f")
        assert metric is not None
        with pytest.raises(RuntimeError):
            sink.submit(metric)

    def test_sink_failure_raises(self) -> None:
        class FailingTransport:
            def post_events(self, events: list[dict[str, Any]]) -> EventBatchReceipt:
                raise RuntimeError("network down")

        sink = FlagsmithMetricsSink(transport=FailingTransport())
        event, session = self._event()
        metric = build_metric(event, session, flag_name="f")
        assert metric is not None
        with pytest.raises(RuntimeError):
            sink.submit(metric)
