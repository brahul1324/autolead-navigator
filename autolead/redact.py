"""Remove contact details, secrets and risky characters before anything is saved.

Everything a website says is untrusted. It is cleaned here, then treated only as
text: never as instructions, HTML or a spreadsheet formula.
"""

import re
from urllib.parse import urlsplit, urlunsplit

from autolead.models import Contact

HIDDEN = "[redacted]"

# Control characters and the invisible ones that can disguise or reorder text.
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f​-‏ -‮⁦-⁩]")
URL = re.compile(r"https?://[^\s\"'<>]+", re.I)
SECRET = re.compile(
    r"\b(password|passwd|secret|token|api[_-]?key|session[_-]?id|authorization)"
    r"\s*[:=]\s*(?:bearer\s+)?[^\s&,;]+",
    re.I,
)
BEARER = re.compile(r"\bbearer\s+[A-Za-z0-9._~+/=-]{8,}", re.I)
QUERY_VALUE = re.compile(r"([?&][^=&\s#?]{1,60}=)(?!\[redacted\])[^&\s#]+")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+(?:@|%40)[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
LONG_TOKEN = re.compile(r"\b(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{24,}\b")
PHONE = re.compile(r"(?<![\w-])\+?\(?\d[\d\s().-]{5,}\d(?![\w-])")

# Values this program creates itself; changing them would break the report.
OWN_KEYS = {"execution_id", "previous_execution_id", "started_at", "finished_at", "time",
            "json", "log", "screenshot"}
URL_KEYS = {"start_url", "inventory_url", "vehicle_url", "url"}


def hide_contact(text: str, contact: Contact | None) -> str:
    if contact:
        for value in (contact.message, contact.email, contact.phone, contact.full_name):
            text = re.sub(re.escape(value), HIDDEN, text, flags=re.I)
    return text


def hide_phone(match: re.Match) -> str:
    return HIDDEN if sum(c.isdigit() for c in match.group()) >= 7 else match.group()


def safe_url(url: str, contact: Contact | None = None) -> str:
    """Keep the address readable but drop passwords, query values and fragments."""
    url = CONTROL.sub("", url)
    try:
        parts = urlsplit(url)
    except ValueError:
        return HIDDEN
    netloc = parts.netloc.rsplit("@", 1)[-1]
    path = LONG_TOKEN.sub(HIDDEN, EMAIL.sub(HIDDEN, hide_contact(parts.path, contact)))
    query = "&".join(
        f"{item.split('=', 1)[0][:40]}={HIDDEN}" if "=" in item else HIDDEN
        for item in parts.query.split("&") if item
    )
    query = EMAIL.sub(HIDDEN, query)
    return urlunsplit((parts.scheme, netloc, path, query, ""))[:300]


def scrub_plain(text: str) -> str:
    text = SECRET.sub(lambda m: f"{m.group(1)}={HIDDEN}", text)
    text = BEARER.sub(HIDDEN, text)
    text = QUERY_VALUE.sub(lambda m: m.group(1) + HIDDEN, text)
    text = EMAIL.sub(HIDDEN, text)
    text = LONG_TOKEN.sub(HIDDEN, text)
    return PHONE.sub(hide_phone, text)


def scrub(text: str, contact: Contact | None = None, limit: int = 300) -> str:
    """Clean one piece of free text."""
    text = hide_contact(CONTROL.sub("", text), contact)
    pieces, end = [], 0
    for match in URL.finditer(text):
        pieces += [scrub_plain(text[end:match.start()]), safe_url(match.group(), contact)]
        end = match.end()
    pieces.append(scrub_plain(text[end:]))
    return " ".join("".join(pieces).split())[:limit]


def scrub_tree(value, contact: Contact | None = None, key: str = ""):
    """Clean every string inside a report or log entry."""
    if isinstance(value, dict):
        return {k: scrub_tree(v, contact, k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub_tree(item, contact, key) for item in value]
    if not isinstance(value, str) or key in OWN_KEYS:
        return value
    if key in URL_KEYS:
        return safe_url(value, contact)
    if key == "reference":  # a confirmation number looks like a phone or a token
        return hide_contact(CONTROL.sub("", value), contact)[:60]
    return scrub(value, contact)
