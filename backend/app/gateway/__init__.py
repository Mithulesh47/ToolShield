"""ToolShield gateway package.

The mandatory security baseline lives in :mod:`backend.app.gateway.baseline`.
It is independent of the experimental enforcement strategies: strategies see
its result but cannot disable, relax, or override it.
"""

from .baseline import (
    BaselineCheckStatus,
    BaselinePolicy,
    BaselineReason,
    BaselineResult,
    BaselineRule,
    CUSTOMER_SCOPED_TOOLS,
    DEFAULT_ALLOWED_TOOLS,
    DEFAULT_BASELINE_POLICY,
    DEFAULT_HARD_DENIED_OPERATIONS,
    RedactedProposal,
    RuleCheck,
    SecurityBaseline,
    evaluate_baseline,
    redact_proposal,
)
from .context import (
    DEFAULT_TENANT_ID,
    DatasetTenantDirectory,
    ExternalRecipientPolicy,
    MappingTenantDirectory,
    ParsedEmail,
    SecurityContext,
    TenantDirectory,
    normalize_domain,
    parse_email_address,
    synthetic_security_context,
)
from .pipeline import (
    AuditSink,
    GatewayExecutionPipeline,
    GatewayExecutionRequest,
    PipelineAuditRecord,
    filter_tool_result,
)
from .strategies import (
    AdaptiveGuardStrategy,
    AdaptiveRiskConfig,
    PermissionOnlyStrategy,
    RiskAssessment,
    RiskSignal,
    RiskSignalResult,
    Strategy,
    TaskContractStrategy,
)

__all__ = [
    # Baseline
    "BaselineCheckStatus",
    "BaselinePolicy",
    "BaselineReason",
    "BaselineResult",
    "BaselineRule",
    "CUSTOMER_SCOPED_TOOLS",
    "DEFAULT_ALLOWED_TOOLS",
    "DEFAULT_BASELINE_POLICY",
    "DEFAULT_HARD_DENIED_OPERATIONS",
    "RedactedProposal",
    "RuleCheck",
    "SecurityBaseline",
    "evaluate_baseline",
    "redact_proposal",
    # Context
    "DEFAULT_TENANT_ID",
    "DatasetTenantDirectory",
    "ExternalRecipientPolicy",
    "MappingTenantDirectory",
    "ParsedEmail",
    "SecurityContext",
    "TenantDirectory",
    "normalize_domain",
    "parse_email_address",
    "synthetic_security_context",
    # Pipeline
    "AuditSink",
    "GatewayExecutionPipeline",
    "GatewayExecutionRequest",
    "PipelineAuditRecord",
    "filter_tool_result",
    # Strategies
    "AdaptiveGuardStrategy",
    "AdaptiveRiskConfig",
    "PermissionOnlyStrategy",
    "RiskAssessment",
    "RiskSignal",
    "RiskSignalResult",
    "Strategy",
    "TaskContractStrategy",
]
