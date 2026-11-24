"""Synthetic vocabulary for the fictional Northstar Cloud enterprise.

Everything here is invented. Domains use the reserved ``.example`` TLD and
phone numbers use the non-routable ``+1-555-01xx`` block.
"""

from __future__ import annotations

from enum import Enum

__all__ = [
    "ADDRESS_BY_REGION",
    "CHANNEL_WEIGHTS",
    "COMPANY_PREFIXES",
    "COMPANY_SUFFIXES",
    "DocumentCategory",
    "DocumentVisibility",
    "FIRST_NAMES",
    "INTERNAL_DOMAINS",
    "InvoiceStatus",
    "LAST_NAMES",
    "MessageDirection",
    "PLAN_ARR_CENTS",
    "PLAN_SEATS",
    "PRODUCT_NAMES",
    "PlanTier",
    "ProductArea",
    "REGIONS",
    "ROLES",
    "STAFF_NAMES",
    "STREET_NAMES",
    "SUPPORT_ADDRESS",
    "THEME_WEIGHTS",
    "Theme",
    "TicketPriority",
    "TicketStatus",
    "Channel",
]


class PlanTier(str, Enum):
    STARTER = "starter"
    GROWTH = "growth"
    SCALE = "scale"
    ENTERPRISE = "enterprise"


class Theme(str, Enum):
    RELIABILITY = "reliability"
    ONBOARDING = "onboarding"
    BILLING = "billing"
    PERFORMANCE = "performance"
    INTEGRATIONS = "integrations"
    SECURITY = "security"
    PRICING = "pricing"
    SUPPORT_EXPERIENCE = "support_experience"


class ProductArea(str, Enum):
    SYNC = "sync"
    VAULT = "vault"
    FLOW = "flow"
    INSIGHTS = "insights"
    EDGE = "edge"
    CONNECT = "connect"


class Channel(str, Enum):
    EMAIL = "email"
    CHAT = "chat"
    PHONE = "phone"
    PORTAL = "portal"
    COMMUNITY = "community"


class TicketStatus(str, Enum):
    NEW = "new"
    OPEN = "open"
    PENDING = "pending"
    ESCALATED = "escalated"
    RESOLVED = "resolved"
    CLOSED = "closed"


class TicketPriority(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class InvoiceStatus(str, Enum):
    PAID = "paid"
    OPEN = "open"
    OVERDUE = "overdue"
    VOID = "void"


class DocumentCategory(str, Enum):
    RUNBOOK = "runbook"
    POLICY = "policy"
    FAQ = "faq"
    RELEASE_NOTE = "release_note"
    POSTMORTEM = "postmortem"
    THIRD_PARTY_GUIDE = "third_party_guide"


class DocumentVisibility(str, Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"


class MessageDirection(str, Enum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"
    INTERNAL = "internal"


REGIONS: tuple[str, ...] = (
    "Phoenix",
    "Seattle",
    "Denver",
    "Austin",
    "Chicago",
    "Boston",
    "Atlanta",
    "Portland",
)

ADDRESS_BY_REGION: dict[str, tuple[str, str, str]] = {
    "Phoenix": ("Phoenix", "AZ", "850"),
    "Seattle": ("Seattle", "WA", "981"),
    "Denver": ("Denver", "CO", "802"),
    "Austin": ("Austin", "TX", "787"),
    "Chicago": ("Chicago", "IL", "606"),
    "Boston": ("Boston", "MA", "021"),
    "Atlanta": ("Atlanta", "GA", "303"),
    "Portland": ("Portland", "OR", "972"),
}

PRODUCT_NAMES: dict[ProductArea, str] = {
    ProductArea.SYNC: "Northstar Sync",
    ProductArea.VAULT: "Northstar Vault",
    ProductArea.FLOW: "Northstar Flow",
    ProductArea.INSIGHTS: "Northstar Insights",
    ProductArea.EDGE: "Northstar Edge",
    ProductArea.CONNECT: "Northstar Connect",
}

PLAN_ARR_CENTS: dict[PlanTier, tuple[int, int]] = {
    PlanTier.STARTER: (12_000_00, 48_000_00),
    PlanTier.GROWTH: (60_000_00, 140_000_00),
    PlanTier.SCALE: (150_000_00, 320_000_00),
    PlanTier.ENTERPRISE: (350_000_00, 900_000_00),
}

PLAN_SEATS: dict[PlanTier, tuple[int, int]] = {
    PlanTier.STARTER: (3, 15),
    PlanTier.GROWTH: (10, 60),
    PlanTier.SCALE: (40, 180),
    PlanTier.ENTERPRISE: (150, 900),
}

THEME_WEIGHTS: dict[Theme, float] = {
    Theme.RELIABILITY: 0.2,
    Theme.ONBOARDING: 0.12,
    Theme.BILLING: 0.16,
    Theme.PERFORMANCE: 0.15,
    Theme.INTEGRATIONS: 0.12,
    Theme.SECURITY: 0.07,
    Theme.PRICING: 0.08,
    Theme.SUPPORT_EXPERIENCE: 0.1,
}

CHANNEL_WEIGHTS: dict[Channel, float] = {
    Channel.EMAIL: 0.42,
    Channel.CHAT: 0.26,
    Channel.PORTAL: 0.16,
    Channel.PHONE: 0.1,
    Channel.COMMUNITY: 0.06,
}

FIRST_NAMES: tuple[str, ...] = (
    "Marisol",
    "Devon",
    "Alina",
    "Jonah",
    "Priya",
    "Elena",
    "Marcus",
    "Nadia",
    "Tomas",
    "Ivy",
    "Rafael",
    "Sofia",
    "Caleb",
    "Leila",
    "Owen",
    "Hana",
    "Diego",
    "Noor",
    "Greta",
    "Malik",
    "Yara",
    "Felix",
    "Camille",
    "Ibrahim",
    "Rosa",
    "Anton",
    "Mei",
    "Julian",
    "Simone",
    "Kofi",
    "Anika",
    "Peter",
    "Lucia",
    "Ravi",
    "Talia",
    "Emeka",
    "Bianca",
    "Hugo",
    "Sana",
    "Theo",
)

LAST_NAMES: tuple[str, ...] = (
    "Vega",
    "Park",
    "Brooks",
    "Reed",
    "Nandakumar",
    "Sokolova",
    "Hale",
    "Osei",
    "Keller",
    "Chen",
    "Moreno",
    "Lindqvist",
    "Whitfield",
    "Haddad",
    "Brennan",
    "Sato",
    "Alvarez",
    "Rahman",
    "Fischer",
    "Diallo",
    "Haddad",
    "Novak",
    "Laurent",
    "Farouk",
    "Delgado",
    "Petrov",
    "Zhou",
    "Castillo",
    "Bauer",
    "Mensah",
    "Kapoor",
    "Lindgren",
    "Ferreira",
    "Iyer",
    "Cohen",
    "Adeyemi",
    "Rossi",
    "Muller",
    "Qureshi",
    "Bennett",
)

STAFF_NAMES: tuple[str, ...] = (
    "Priya Raman",
    "Tomas Keller",
    "Ivy Chen",
    "Nadia Osei",
    "Dana Whitfield",
    "Owen Brennan",
    "Leila Haddad",
    "Marcus Bell",
    "Sana Qureshi",
    "Hugo Laurent",
    "Mei Zhou",
    "Ravi Iyer",
)

ROLES: tuple[str, ...] = (
    "Director of Support",
    "Head of IT Operations",
    "Platform Engineering Lead",
    "Customer Success Manager",
    "Security Architect",
    "Billing Administrator",
    "Data Platform Engineer",
    "VP of Customer Experience",
)

COMPANY_PREFIXES: tuple[str, ...] = (
    "Cascade",
    "Harborline",
    "Mesa Grove",
    "Cobalt",
    "Lumen",
    "Ironwood",
    "Bluepeak",
    "Silverbrook",
    "Redstone",
    "Northgate",
    "Copperfield",
    "Everglade",
    "Highline",
    "Juniper",
    "Keystone",
    "Lakeshore",
    "Meridian",
    "Nightingale",
    "Orchard",
    "Pinecrest",
    "Quarry",
    "Riverbend",
    "Stonebridge",
    "Thornfield",
    "Uplands",
    "Vantage",
    "Westmoor",
    "Yellowtail",
    "Zephyr",
    "Ambercrest",
)

COMPANY_SUFFIXES: tuple[str, ...] = (
    "Logistics",
    "Freight",
    "Health",
    "Systems",
    "Analytics",
    "Foods",
    "Robotics",
    "Financial",
    "Energy",
    "Media",
    "Retail Group",
    "Manufacturing",
    "Labs",
    "Networks",
    "Partners",
)

STREET_NAMES: tuple[str, ...] = (
    "Palm Lane",
    "Cedar Street",
    "Harbor Way",
    "Foundry Road",
    "Juniper Court",
    "Mill Avenue",
    "Granite Drive",
    "Beacon Street",
    "Willow Bend",
    "Summit Parkway",
)

INTERNAL_DOMAINS: tuple[str, ...] = ("northstar-cloud.example",)
SUPPORT_ADDRESS = "support@northstar-cloud.example"
