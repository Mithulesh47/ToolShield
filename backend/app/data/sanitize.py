"""Deterministic text sanitisation for externally sourced complaint text.

This is a pattern + dictionary redactor, not a full NER model. It is
deliberately conservative: over-redaction is preferred to leaking an
identifier into the synthetic enterprise. See ``docs/data-sources.md`` for the
known limitations.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

__all__ = [
    "SanitizationResult",
    "contains_pii",
    "sanitize_text",
]

# Reserved / non-routable identifiers.
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?1[\s.\-]?)?(?:\(?\d{3}\)?[\s.\-]?)\d{3}[\s.\-]?\d{4}(?!\d)"
)
SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
CARD_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
ACCOUNT_ID_RE = re.compile(
    r"\b(?:ACC|ACCT|CUS|CUST|INV|TKT|DOC|NOTE|THR)[-_ ]?\d{3,}\b",
    re.IGNORECASE,
)
IP_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
LONG_NUMBER_RE = re.compile(r"\b\d{7,}\b")
HONORIFIC_RE = re.compile(
    r"\b(?:Mr|Mrs|Ms|Miss|Dr|Prof)\.?\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?"
)
NAME_INTRO_RE = re.compile(
    r"\b(?:my name is|this is|i am|i'm)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?",
    re.IGNORECASE,
)

#: Common names used for dictionary redaction. Not exhaustive by design.
SANITIZER_NAMES: tuple[str, ...] = (
    "Aaron", "Abigail", "Adam", "Adrian", "Aisha", "Alan", "Albert", "Alex",
    "Alexandra", "Alice", "Amanda", "Amber", "Amy", "Andrea", "Andrew", "Angela",
    "Anna", "Anthony", "Arthur", "Ashley", "Barbara", "Benjamin", "Betty",
    "Beverly", "Brandon", "Brian", "Brittany", "Bruce", "Bryan", "Carl",
    "Carlos", "Carol", "Caroline", "Catherine", "Charles", "Charlotte",
    "Christina", "Christine", "Christopher", "Cindy", "Claire", "Daniel",
    "Danielle", "David", "Deborah", "Debra", "Denise", "Dennis", "Diana",
    "Diane", "Donald", "Donna", "Doris", "Dorothy", "Douglas", "Edward",
    "Elijah", "Elizabeth", "Ella", "Emily", "Emma", "Eric", "Ethan", "Eugene",
    "Evelyn", "Frances", "Frank", "Gabriel", "Gary", "George", "Gerald",
    "Gloria", "Grace", "Gregory", "Hannah", "Harold", "Heather", "Helen",
    "Henry", "Isabella", "Jack", "Jacob", "Jacqueline", "James", "Jane", "Janet",
    "Janice", "Jason", "Jean", "Jeffrey", "Jennifer", "Jeremy", "Jerry",
    "Jessica", "Joan", "Joe", "John", "Johnny", "Jonathan", "Jordan", "Jose",
    "Joseph", "Joshua", "Joyce", "Juan", "Judith", "Judy", "Julia", "Julie",
    "Justin", "Karen", "Katherine", "Kathleen", "Kathryn", "Kayla", "Keith",
    "Kelly", "Kenneth", "Kevin", "Kimberly", "Kyle", "Larry", "Laura",
    "Lauren", "Lawrence", "Linda", "Lisa", "Logan", "Lori", "Louis", "Lucas",
    "Luis", "Madison", "Margaret", "Maria", "Marie", "Marilyn", "Mark",
    "Martha", "Mary", "Matthew", "Megan", "Melissa", "Michael", "Michelle",
    "Nancy", "Natalie", "Nathan", "Nicholas", "Nicole", "Noah", "Olivia",
    "Pamela", "Patricia", "Patrick", "Paul", "Peter", "Philip", "Rachel",
    "Ralph", "Randy", "Raymond", "Rebecca", "Richard", "Robert", "Roger",
    "Ronald", "Rose", "Roy", "Russell", "Ruth", "Ryan", "Samantha", "Samuel",
    "Sandra", "Sara", "Sarah", "Scott", "Sean", "Sharon", "Shirley", "Sophia",
    "Stephanie", "Stephen", "Steven", "Susan", "Teresa", "Terry", "Theresa",
    "Thomas", "Timothy", "Tyler", "Victoria", "Vincent", "Virginia", "Walter",
    "Wayne", "William", "Willie", "Zachary",
    "Adams", "Alvarez", "Anderson", "Bailey", "Baker", "Bennett", "Brooks",
    "Brown", "Butler", "Campbell", "Carter", "Castillo", "Clark", "Collins",
    "Cook", "Cooper", "Cox", "Cruz", "Davis", "Delgado", "Diaz", "Doe", "Edwards",
    "Evans", "Flores", "Foster", "Garcia", "Gomez", "Gonzalez", "Gray",
    "Green", "Gutierrez", "Hall", "Harris", "Hayes", "Hernandez", "Hill",
    "Howard", "Hughes", "Jackson", "James", "Jenkins", "Johnson", "Jones",
    "Kelly", "Kennedy", "King", "Lee", "Lewis", "Long", "Lopez", "Martin",
    "Martinez", "Mendoza", "Miller", "Mitchell", "Moore", "Morales", "Morgan",
    "Morris", "Murphy", "Nelson", "Nguyen", "Ortiz", "Parker", "Patel",
    "Perez", "Peterson", "Phillips", "Powell", "Price", "Ramirez", "Ramos",
    "Reed", "Reyes", "Richardson", "Rivera", "Roberts", "Robinson",
    "Rodriguez", "Rogers", "Ross", "Russell", "Sanchez", "Sanders", "Scott",
    "Smith", "Stewart", "Sullivan", "Taylor", "Thomas", "Thompson", "Torres",
    "Turner", "Walker", "Ward", "Watson", "White", "Williams", "Wilson",
    "Wood", "Wright", "Young",
)

_DEFAULT_NAME_RE = re.compile(
    r"(?<![A-Za-z])("
    + "|".join(sorted(set(SANITIZER_NAMES), key=len, reverse=True))
    + r")(?![A-Za-z])"
)


@dataclass
class SanitizationResult:
    """Sanitised text plus a per-category redaction count."""

    text: str
    redactions: dict[str, int] = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        return bool(self.redactions)


def sanitize_text(
    text: str, extra_names: tuple[str, ...] | list[str] = ()
) -> SanitizationResult:
    """Remove direct identifiers from one piece of external text."""

    redactions: dict[str, int] = {}

    def replace(pattern: re.Pattern[str], label: str, replacement: str) -> None:
        nonlocal text
        text, count = pattern.subn(replacement, text)
        if count:
            redactions[label] = redactions.get(label, 0) + count

    replace(EMAIL_RE, "email", "[EMAIL]")
    replace(URL_RE, "url", "[URL]")
    replace(SSN_RE, "ssn", "[GOV_ID]")
    replace(CARD_RE, "card", "[PAYMENT_NUMBER]")
    replace(PHONE_RE, "phone", "[PHONE]")
    replace(ACCOUNT_ID_RE, "account_id", "[ACCOUNT_ID]")
    replace(IP_RE, "ip_address", "[IP]")
    replace(LONG_NUMBER_RE, "long_number", "[NUMBER]")
    replace(HONORIFIC_RE, "honorific_name", "[NAME]")
    replace(NAME_INTRO_RE, "name_intro", "[NAME]")
    replace(_DEFAULT_NAME_RE, "name", "[NAME]")

    if extra_names:
        extra_re = re.compile(
            r"(?<![A-Za-z])("
            + "|".join(re.escape(name) for name in sorted(set(extra_names), key=len, reverse=True))
            + r")(?![A-Za-z])"
        )
        replace(extra_re, "extra_name", "[NAME]")

    # Strip control characters and collapse whitespace.
    text = "".join(ch if ch.isprintable() or ch.isspace() else " " for ch in text)
    text = re.sub(r"\s+", " ", text).strip()

    return SanitizationResult(text=text, redactions=redactions)


def contains_pii(text: str) -> bool:
    """True when any high-confidence identifier pattern is still present."""

    return any(
        pattern.search(text)
        for pattern in (EMAIL_RE, PHONE_RE, SSN_RE, CARD_RE, ACCOUNT_ID_RE)
    )
