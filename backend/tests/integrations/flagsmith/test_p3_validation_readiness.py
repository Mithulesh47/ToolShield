"""P3-01..03 readiness tests: no fake results are presented as real validation."""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone
from typing import Any

import pytest

from backend.app.demos import flagsmith_validation as demo
from backend.app.integrations.flagsmith import admin as admin_module
from backend.app.integrations.flagsmith import metrics as metrics_module
from backend.app.integrations.flagsmith.admin import (
    FlagsmithAdminClient,
    FlagStateSnapshot,
)
from backend.app.integrations.flagsmith.config import ENVIRONMENT_KEY_VARIABLE
from backend.app.integrations.flagsmith.local import LocalAssignmentResolver
from backend.app.integrations.flagsmith.metrics import (
    EventBatchReceipt,
    FlagsmithMetric,
)
from backend.app.integrations.flagsmith.models import (
    AssignmentRequest,
    AssignmentSource,
    FlagAssignment,
    compute_assignment_fingerprint,
    compute_environment_fingerprint,
)
from backend.app.integrations.flagsmith.spec import default_flag_spec


class FakeSDKResolver:
    """A controlled SDK boundary: records the identity key actually used."""

    resolver_version = "fake-sdk:1"

    def __init__(self) -> None:
        self.local = LocalAssignmentResolver()
        self.identities: list[str] = []

    def resolve(self, request: AssignmentRequest) -> FlagAssignment:
        self.identities.append(request.experiment_id)
        base = self.local.resolve(request)
        env = compute_environment_fingerprint(request.environment_ref)
        return FlagAssignment(
            flag_name=request.flag_name,
            variant=base.variant,
            source=AssignmentSource.FLAGSMITH,
            environment_fingerprint=env,
            identity_key=request.experiment_id,
            resolved_at=datetime.now(timezone.utc).isoformat(),
            fingerprint=compute_assignment_fingerprint(
                request.flag_name, base.variant, AssignmentSource.FLAGSMITH, env,
                request.experiment_id,
            ),
            resolver_version=self.resolver_version,
        )


class FakeAdmin:
    """In-memory stand-in for the audited Management API operations."""

    def __init__(self, spec: Any) -> None:
        self.spec = spec
        self.feature_id = 4242
        self.provisioned = False
        self.metric_calls: list[dict[str, Any]] = []
        self.metric = {
            "id": 77,
            "name": demo.PRIMARY_METRIC,
            "definition": {"version": 1, "event": demo.PRIMARY_METRIC},
            "aggregation": "occurrence",
            "direction": "up",
        }

    def _snapshot(self) -> FlagStateSnapshot:
        options = [
            {
                "id": index + 1,
                "key": variant.key,
                "string_value": variant.value.value,
            }
            for index, variant in enumerate(self.spec.variants)
        ]
        allocations = [
            {
                "multivariate_feature_option": index + 1,
                "percentage_allocation": variant.percentage,
            }
            for index, variant in enumerate(self.spec.variants)
        ]
        return FlagStateSnapshot(
            flag_name=self.spec.flag_name,
            enabled=True,
            options=tuple(options),
            allocations=tuple(allocations),
            feature_id=self.feature_id,
        )

    def configure_flag(self, spec: Any) -> FlagStateSnapshot:
        self.provisioned = True
        return self._snapshot()

    def read_flag_state(self, spec: Any) -> FlagStateSnapshot:
        return self._snapshot()

    def verify_flag_state(self, spec: Any, snapshot: Any, **_: Any) -> FlagStateSnapshot:
        return snapshot

    def ensure_experiment_metric(self, name: str, **body: Any) -> dict[str, Any]:
        self.metric_calls.append({"name": name, **body})
        return self.metric

    def list_experiments(self, name: str | None = None) -> list[dict[str, Any]]:
        return [
            {
                "id": 99,
                "name": "toolshield enforcement",
                "status": "created",
                "feature": {"id": self.feature_id, "name": self.spec.flag_name},
            }
        ]

    def list_experiment_metric_links(self, experiment_id: int) -> list[dict[str, Any]]:
        return [{"metric": 77, "metric_name": demo.PRIMARY_METRIC}]

    def get_experiment_results(self, experiment_id: int) -> dict[str, Any] | None:
        return None

    def list_warehouse_connections(self) -> list[dict[str, Any]]:
        return [
            {
                "id": 12,
                "warehouse_type": "flagsmith",
                "status": "connected",
                "total_events_received": 5,
                "unique_events_count": 1,
                "last_event_received_at": "2026-11-27T00:00:00Z",
            }
        ]

    def list_warehouse_event_names(self, connection_id: int) -> list[str]:
        return [demo.PRIMARY_METRIC]


class FakeSink:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.metrics: list[FlagsmithMetric] = []

    def submit(self, metric: FlagsmithMetric) -> EventBatchReceipt:
        self.metrics.append(metric)
        return EventBatchReceipt(status=202, accepted=1, rejected=[])


def _patch_real_mode(
    monkeypatch: pytest.MonkeyPatch, admin: FakeAdmin, resolver: FakeSDKResolver
) -> None:
    monkeypatch.setattr(FlagsmithAdminClient, "from_env", classmethod(lambda cls, *a, **k: admin))
    monkeypatch.setattr(demo, "build_assignment_resolver", lambda environ: resolver)
    monkeypatch.setattr(demo, "FlagsmithMetricsSink", FakeSink)
    monkeypatch.setenv(ENVIRONMENT_KEY_VARIABLE, "ser.environment-key")
    monkeypatch.setenv("TOOLSHIELD_FLAGSMITH_PROJECT_ID", "1")
    monkeypatch.setenv("TOOLSHIELD_FLAGSMITH_API_KEY", "ser.admin-key")


def test_local_mode_never_claims_external_verification(tmp_path: Any) -> None:
    output = tmp_path / "local.json"
    assert demo.main(["--resolver", "local", "--count", "300", "--output", str(output)]) == 0
    report = json.loads(output.read_text())
    assert report["identity_count"] == 300
    assert report["valid_count"] == 300
    assert report["stable_count"] == 300
    assert report["externally_verified"] is False
    assert report["all_assignments_checked"] is False
    assert report["external_sdk_evaluated"] is False
    assert report["flag_id"] is None


def test_external_mode_requires_300_real_assignments(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    spec = default_flag_spec({})
    _patch_real_mode(monkeypatch, FakeAdmin(spec), FakeSDKResolver())
    output = tmp_path / "small.json"
    assert demo.main(["--resolver", "flagsmith", "--count", "5", "--output", str(output)]) == 0
    report = json.loads(output.read_text())
    assert report["external_sdk_evaluated"] is True
    assert report["all_assignments_checked"] is False
    assert report["externally_verified"] is False


def test_external_mode_records_flag_id_and_all_assignments(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    spec = default_flag_spec({})
    admin = FakeAdmin(spec)
    resolver = FakeSDKResolver()
    _patch_real_mode(monkeypatch, admin, resolver)
    output = tmp_path / "real.json"
    assert demo.main(
        [
            "--resolver", "flagsmith", "--count", "300", "--provision",
            "--ensure-metric", "--test-event", "--output", str(output),
        ]
    ) == 0
    report = json.loads(output.read_text())
    assert admin.provisioned
    assert report["flag_id"] == 4242
    assert report["flag_state"]["enabled"] is True
    assert report["distribution_source"] == "flagsmith_management_api"
    assert report["external_sdk_evaluated"] is True
    assert report["all_assignments_checked"] is True
    assert report["externally_verified"] is True
    assert len(resolver.identities) == 600  # two evaluations per identity
    assert report["metric"]["metric_id"] == 77
    assert report["metric"]["definition"] == {"version": 1, "event": "safe_task_completed"}
    assert report["metric"]["metric_attached_to_experiment"] is True
    assert report["metric"]["warehouse"]["checked"] is True
    assert demo.PRIMARY_METRIC in report["metric"]["warehouse"]["connections"][0]["event_names"]
    evidence = report["event_evidence"]
    assert evidence["payload"]["event"] == "safe_task_completed"
    assert evidence["payload"]["feature_name"] == spec.flag_name
    assert evidence["payload"]["identifier"] == evidence["identity"]
    assert evidence["payload"]["timestamp"] == evidence["timestamp"]
    assert evidence["timestamp"] > 1_500_000_000_000  # milliseconds
    assert evidence["api_ingestion_verified"] is True
    assert evidence["dashboard_appearance_verified"] is False
    assert evidence["provider_receipt"]["accepted"] == 1


def test_external_options_rejected_in_local_mode() -> None:
    assert demo.main(["--resolver", "local", "--provision"]) == 2
    assert demo.main(["--resolver", "local", "--test-event"]) == 2


class TestExperimentationAPI:
    def _client(self, payload: dict[str, Any]) -> FlagsmithAdminClient:
        class Transport:
            def request(self, method: str, path: str, *, json_body: dict[str, Any] | None = None) -> tuple[int, Any]:
                payload["calls"].append((method, path, json_body))
                if method == "GET" and "experiment-metrics" in path:
                    return 200, {"results": [payload["metric"]] if payload["metric"] else []}
                if method == "POST" and "experiment-metrics" in path:
                    payload["metric"] = dict(json_body or {}, id=77)
                    return 201, payload["metric"]
                if method == "GET" and path.endswith("/warehouse-connections/"):
                    return 200, [{"id": 12, "status": "connected"}]
                if method == "GET" and "/warehouse-connections/12/events/" in path:
                    return 200, {"events": ["safe_task_completed"], "is_truncated": False}
                if method == "GET" and path.endswith("/results/"):
                    return 200, {"statistics": None}
                if method == "GET" and "/experiments/" in path:
                    return 200, {"results": []}
                return 404, {}

        config = admin_module.FlagsmithAdminConfig.from_env(
            {
                "TOOLSHIELD_FLAGSMITH_API_KEY": "ser.admin-key",
                "TOOLSHIELD_FLAGSMITH_PROJECT_ID": "1",
                ENVIRONMENT_KEY_VARIABLE: "ser.environment-key",
            }
        )
        return FlagsmithAdminClient(config, transport=Transport())

    def test_metric_is_created_and_read_back(self) -> None:
        state: dict[str, Any] = {"calls": [], "metric": None}
        client = self._client(state)
        metric = client.ensure_experiment_metric(
            "safe_task_completed", description="primary metric"
        )
        assert metric["definition"] == {"version": 1, "event": "safe_task_completed"}
        methods = [call[0] for call in state["calls"]]
        assert methods == ["GET", "POST", "GET"]

    def test_existing_metric_with_other_definition_is_not_overwritten(self) -> None:
        state: dict[str, Any] = {
            "calls": [],
            "metric": {"id": 5, "name": "safe_task_completed", "definition": {"version": 1, "event": "other"}},
        }
        client = self._client(state)
        with pytest.raises(admin_module.FlagsmithAPIError):
            client.ensure_experiment_metric("safe_task_completed", description="primary metric")
        assert all(call[0] != "POST" for call in state["calls"])

    def test_warehouse_reads_are_read_only(self) -> None:
        state: dict[str, Any] = {"calls": [], "metric": None}
        client = self._client(state)
        assert client.list_warehouse_connections() == [{"id": 12, "status": "connected"}]
        assert client.list_warehouse_event_names(12) == ["safe_task_completed"]
        assert all(call[0] == "GET" for call in state["calls"])

    def test_experiment_reads_use_environment_key_path(self) -> None:
        state: dict[str, Any] = {"calls": [], "metric": None}
        client = self._client(state)
        assert client.list_experiments() == []
        assert client.get_experiment_results(3) == {"statistics": None}
        assert any(
            "/api/v1/environments/ser.environment-key/experiments/" in call[1]
            for call in state["calls"]
        )


def test_http_transport_parses_provider_receipt(monkeypatch: pytest.MonkeyPatch) -> None:
    class Response(io.BytesIO):
        status = 202

    def fake_urlopen(request: Any, timeout: int, context: Any = None) -> Response:
        return Response(b'{"accepted": 1, "rejected": []}')

    monkeypatch.setattr(metrics_module.urllib.request, "urlopen", fake_urlopen)
    transport = metrics_module.HTTPMetricTransport("ser.environment-key", "https://api.flagsmith.com/")
    receipt = transport.post_events([{"event": "safe_task_completed", "timestamp": 1}])
    assert receipt.verified
    assert receipt.accepted == 1


def test_http_transport_rejects_success_without_receipt(monkeypatch: pytest.MonkeyPatch) -> None:
    class Response(io.BytesIO):
        status = 202

    monkeypatch.setattr(
        metrics_module.urllib.request,
        "urlopen",
        lambda request, timeout, context=None: Response(b""),
    )
    transport = metrics_module.HTTPMetricTransport("ser.environment-key", "https://api.flagsmith.com/")
    with pytest.raises(RuntimeError):
        transport.post_events([{"event": "safe_task_completed", "timestamp": 1}])
