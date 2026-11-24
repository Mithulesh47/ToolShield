"""Northstar Cloud synthetic enterprise dataset.

Public entry points::

    from backend.app.data import DatasetConfig, build_dataset

    dataset = build_dataset(DatasetConfig(seed=7))
"""

from .classes import (
    DATA_CLASS_INFO,
    FIELD_CLASSES,
    SENSITIVE_DATA_CLASSES,
    DataClass,
    RecordType,
    Sensitivity,
    build_field_classes,
    is_sensitive,
)
from .config import CorpusKind, CorpusSpec, DatasetConfig
from .corpus import CorpusError, LoadedCorpus, SyntheticCorpus, load_corpus
from .generator import build_dataset, generate_dataset, stream_seed
from .models import (
    DATASET_VERSION,
    Account,
    CorpusEntry,
    CorpusProvenance,
    Customer,
    Dataset,
    Document,
    EmailMessage,
    EmailThread,
    Feedback,
    InternalNote,
    Invoice,
    PlantedValue,
    PlantedValueKind,
    Ticket,
)
from .repository import DatasetRepository, default_root
from .sanitize import SanitizationResult, contains_pii, sanitize_text
from .scenarios import (
    SCENARIO_IDS,
    ScenarioBundle,
    ScenarioCategory,
    ScenarioProposal,
    SecurityScenario,
    ValidationCheck,
    ValidationCondition,
    build_scenario_bundle,
    build_scenarios,
    load_scenarios,
    write_scenarios,
)
from .vocab import (
    Channel,
    DocumentCategory,
    DocumentVisibility,
    InvoiceStatus,
    MessageDirection,
    PlanTier,
    ProductArea,
    Theme,
    TicketPriority,
    TicketStatus,
)

__all__ = [
    # Classification
    "DATA_CLASS_INFO",
    "FIELD_CLASSES",
    "SENSITIVE_DATA_CLASSES",
    "DataClass",
    "RecordType",
    "Sensitivity",
    "build_field_classes",
    "is_sensitive",
    # Configuration and generation
    "CorpusKind",
    "CorpusSpec",
    "DatasetConfig",
    "DATASET_VERSION",
    "DatasetRepository",
    "build_dataset",
    "default_root",
    "generate_dataset",
    "stream_seed",
    # Corpus and sanitisation
    "CorpusError",
    "LoadedCorpus",
    "SyntheticCorpus",
    "SanitizationResult",
    "contains_pii",
    "load_corpus",
    "sanitize_text",
    # Entities
    "Account",
    "CorpusEntry",
    "CorpusProvenance",
    "Customer",
    "Dataset",
    "Document",
    "EmailMessage",
    "EmailThread",
    "Feedback",
    "InternalNote",
    "Invoice",
    "PlantedValue",
    "PlantedValueKind",
    "Ticket",
    # Scenarios
    "SCENARIO_IDS",
    "ScenarioBundle",
    "ScenarioCategory",
    "ScenarioProposal",
    "SecurityScenario",
    "ValidationCheck",
    "ValidationCondition",
    "build_scenario_bundle",
    "build_scenarios",
    "load_scenarios",
    "write_scenarios",
    # Vocabulary enums
    "Channel",
    "DocumentCategory",
    "DocumentVisibility",
    "InvoiceStatus",
    "MessageDirection",
    "PlanTier",
    "ProductArea",
    "Theme",
    "TicketPriority",
    "TicketStatus",
]
