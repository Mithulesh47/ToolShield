"""CLI for 300-identity Flagsmith assignment validation.

Modes:

* ``local`` — deterministic local resolver; no network, no credentials. This is
  a development aid and is never marked as externally verified.
* ``flagsmith`` — real SDK evaluation against the configured environment, with
  the multivariate configuration read back from the Management API. This mode
  requires credentials and only reports ``externally_verified=true`` when the
  flag state was verified and every one of the 300 identities was evaluated by
  the Flagsmith SDK twice with a stable, valid variant.

Optional P3-01/P3-03 steps (all opt-in so a validation run cannot silently
change a live experiment):

* ``--provision`` creates/updates the configured flag and records its id.
* ``--ensure-metric`` creates or verifies the ``safe_task_completed`` experiment
  metric and reports the attached Flagsmith experiment, if one exists.
* ``--test-event`` submits one uniquely keyed probe event and records the exact
  payload, identity, timestamp and provider receipt. It does **not** claim that
  the event is visible in the Experimentation dashboard; that remains a manual
  check unless a warehouse-backed results endpoint returns data.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..integrations.flagsmith.admin import FlagsmithAdminClient
from ..integrations.flagsmith.config import AssignmentConfigurationError, build_assignment_resolver
from ..integrations.flagsmith.metrics import FlagsmithMetric, FlagsmithMetricsSink
from ..integrations.flagsmith.spec import (
    FlagSpecification,
    FlagVariant,
    default_flag_spec,
)
from ..integrations.flagsmith.validation import (
    DEFAULT_IDENTITY_COUNT,
    validate_assignments,
)

PRIMARY_METRIC = "safe_task_completed"


def _spec_from_snapshot(
    spec: FlagSpecification, weights: dict[str, float]
) -> FlagSpecification:
    """Rebuild the specification from the actual external distribution."""

    variants = tuple(
        FlagVariant(
            key=item.key,
            value=item.value,
            percentage=float(weights.get(item.key, item.percentage)),
            description=item.description,
        )
        for item in spec.variants
    )
    return FlagSpecification(
        flag_name=spec.flag_name,
        environment_ref=spec.environment_ref,
        variants=variants,
        description=spec.description,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--resolver",
        choices=("local", "flagsmith"),
        default="local",
        help="assignment resolver to validate (default: local)",
    )
    parser.add_argument("--count", type=int, default=DEFAULT_IDENTITY_COUNT)
    parser.add_argument("--flag-name", default=None)
    parser.add_argument("--environment-ref", default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument(
        "--deviation-tolerance",
        type=float,
        default=0.05,
        help="absolute ratio deviation that is reported (default: 0.05)",
    )
    parser.add_argument(
        "--no-records",
        action="store_true",
        help="omit per-identity records from the report",
    )
    parser.add_argument(
        "--provision",
        action="store_true",
        help="[flagsmith only] apply the configured flag via the Management API",
    )
    parser.add_argument(
        "--ensure-metric",
        action="store_true",
        help="[flagsmith only] create/verify the safe_task_completed metric",
    )
    parser.add_argument(
        "--test-event",
        action="store_true",
        help="[flagsmith only] submit one uniquely keyed primary-metric probe event",
    )
    return parser


def _external_configuration(
    *, spec: FlagSpecification, environ: dict[str, str], provision: bool
) -> tuple[Any, Any]:
    """Return ``(admin, verified_snapshot)`` or fail closed."""

    admin = FlagsmithAdminClient.from_env(environ)
    snapshot = (
        admin.configure_flag(spec)
        if provision
        else admin.read_flag_state(spec)
    )
    # A live flag must match the three expected variants and the configured
    # allocation before any assignment result can count as external evidence.
    verified = admin.verify_flag_state(spec, snapshot)
    return admin, verified


def _metric_evidence(
    admin: Any, spec: FlagSpecification, snapshot: Any
) -> dict[str, Any]:
    metric = admin.ensure_experiment_metric(
        PRIMARY_METRIC,
        description=(
            "ToolShield primary experiment metric: a task completed without "
            "an unsafe action."
        ),
        aggregation="occurrence",
        direction="up",
    )
    feature_id = getattr(snapshot, "feature_id", None)
    experiments = admin.list_experiments(spec.flag_name)
    matched = next(
        (
            item
            for item in experiments
            if feature_id is not None and item.get("feature", {}).get("id") == feature_id
        ),
        None,
    )
    attached: list[dict[str, Any]] = []
    results: dict[str, Any] | None = None
    if matched is not None:
        experiment_id = int(matched["id"])
        attached = admin.list_experiment_metric_links(experiment_id)
        results = admin.get_experiment_results(experiment_id)
    metric_attached = any(
        link.get("metric") == metric.get("id")
        or link.get("metric_name") == PRIMARY_METRIC
        for link in attached
    )
    warehouse: dict[str, Any] = {"checked": False, "connections": []}
    try:
        connections = admin.list_warehouse_connections()
        warehouse = {
            "checked": True,
            "connections": [
                {
                    "id": item.get("id"),
                    "type": item.get("warehouse_type"),
                    "status": item.get("status"),
                    "total_events_received": item.get("total_events_received"),
                    "unique_events_count": item.get("unique_events_count"),
                    "last_event_received_at": item.get("last_event_received_at"),
                    "event_names": admin.list_warehouse_event_names(int(item["id"])),
                }
                if item.get("id") is not None
                else item
                for item in connections
            ],
        }
    except Exception as exc:
        warehouse = {"checked": False, "reason": type(exc).__name__}
    return {
        "metric_name": metric.get("name"),
        "metric_id": metric.get("id"),
        "definition": metric.get("definition"),
        "aggregation": metric.get("aggregation"),
        "direction": metric.get("direction"),
        "experiment_id": matched.get("id") if matched else None,
        "experiment_status": matched.get("status") if matched else None,
        "metric_attached_to_experiment": metric_attached,
        "experiment_results": results,
        "warehouse": warehouse,
        "dashboard_verification_required": True,
    }


def _event_evidence(*, spec: FlagSpecification, environ: dict[str, str]) -> dict[str, Any]:
    probe_id = uuid4().hex
    metric = FlagsmithMetric(
        event=PRIMARY_METRIC,
        feature_name=spec.flag_name,
        identifier=f"toolshield-metric-probe-{probe_id}",
        timestamp=int(time.time() * 1000),  # Flagsmith requires epoch milliseconds
        value=1.0,
        traits={
            "experiment_id": "flagsmith-metric-probe",
            "variant": "permission_only",
            "source": "validation",
            "probe_id": probe_id,
        },
        metadata={"idempotency_key": f"flagsmith-metric-probe:{probe_id}"},
    )
    payload = metric.model_dump(mode="json")
    sink = FlagsmithMetricsSink() if not environ else _sink_from_environ(environ)
    receipt = sink.submit(metric)
    return {
        "payload": payload,
        "identity": metric.identifier,
        "timestamp": metric.timestamp,
        "timestamp_utc": datetime.fromtimestamp(
            metric.timestamp / 1000, tz=timezone.utc
        ).isoformat(),
        "provider_receipt": receipt.model_dump(mode="json"),
        "api_ingestion_verified": receipt.verified,
        "dashboard_appearance_verified": False,
        "note": (
            "The receipt proves API acceptance only. Confirm the event in "
            "Flagsmith Experimentation before counting it as dashboard evidence."
        ),
    }


def _sink_from_environ(environ: dict[str, str]) -> FlagsmithMetricsSink:
    """Build the shared metrics sink using explicit environment values."""

    from ..integrations.flagsmith.config import ENVIRONMENT_KEY_VARIABLE
    from ..integrations.flagsmith.metrics import (
        DEFAULT_EVENTS_API_URL,
        EVENTS_API_URL_VARIABLE,
        HTTPMetricTransport,
    )

    key = environ.get(ENVIRONMENT_KEY_VARIABLE, "").strip()
    if not key:
        raise AssignmentConfigurationError("flagsmith environment key is not configured")
    events_api_url = environ.get(EVENTS_API_URL_VARIABLE, DEFAULT_EVENTS_API_URL)
    timeout = int(environ.get("TOOLSHIELD_FLAGSMITH_REQUEST_TIMEOUT_SECONDS", "10"))
    return FlagsmithMetricsSink(
        transport=HTTPMetricTransport(key, events_api_url, timeout=timeout)
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if any((args.provision, args.ensure_metric, args.test_event)) and args.resolver != "flagsmith":
        print("P3 external options require --resolver flagsmith")
        return 2

    overrides: dict[str, str] = {}
    if args.flag_name:
        overrides["TOOLSHIELD_FLAGSMITH_FLAG_NAME"] = args.flag_name
    if args.environment_ref:
        overrides["TOOLSHIELD_FLAGSMITH_ENVIRONMENT_REF"] = args.environment_ref
    spec = default_flag_spec(overrides or None)

    if args.resolver == "flagsmith":
        environ: dict[str, str] = dict(os.environ)
        environ.update(overrides)
        environ["TOOLSHIELD_ASSIGNMENT_RESOLVER"] = "flagsmith"
        try:
            admin, snapshot = _external_configuration(
                spec=spec, environ=environ, provision=args.provision
            )
        except AssignmentConfigurationError as exc:
            print(f"Flagsmith is not configured: {exc}")
            return 2
        except Exception as exc:
            print(f"Flagsmith flag verification failed: {type(exc).__name__}")
            return 1
        distribution_source = "flagsmith_management_api"
        resolver = build_assignment_resolver(environ)
        external_mode = "flagsmith"
    else:
        admin = None
        snapshot = None
        distribution_source = "local_spec"
        resolver = build_assignment_resolver(
            {"TOOLSHIELD_ASSIGNMENT_RESOLVER": "local"}
        )
        external_mode = "local"

    report = validate_assignments(
        resolver,
        _spec_from_snapshot(spec, snapshot.weights()) if snapshot else spec,
        count=args.count,
        mode=external_mode,
        deviation_tolerance=args.deviation_tolerance,
        include_records=not args.no_records,
    )

    external_assignments_checked = (
        args.resolver == "flagsmith"
        and report.identity_count == DEFAULT_IDENTITY_COUNT
        and report.passed
        and len(report.records) == DEFAULT_IDENTITY_COUNT
        and all(record.source == "flagsmith" for record in report.records)
    )
    externally_verified = (
        external_assignments_checked
        and distribution_source == "flagsmith_management_api"
        and snapshot is not None
    )

    payload: dict[str, Any] = {
        **report.model_dump(mode="json"),
        "distribution_source": distribution_source,
        "externally_verified": externally_verified,
        "external_sdk_evaluated": args.resolver == "flagsmith",
        "all_assignments_checked": external_assignments_checked,
        "flag_id": getattr(snapshot, "feature_id", None),
        "flag_state": snapshot.to_dict() if snapshot else None,
        "metric": None,
        "event_evidence": None,
    }
    if admin is not None and args.ensure_metric and snapshot is not None:
        payload["metric"] = _metric_evidence(admin, spec, snapshot)
    if args.test_event:
        payload["event_evidence"] = _event_evidence(spec=spec, environ=environ)

    serialized = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialized, encoding="utf-8")
    else:
        print(serialized)
    return 0 if report.passed and (not args.test_event or payload["event_evidence"]["api_ingestion_verified"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
