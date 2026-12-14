"""Decide what each form field is for, then fill it while offline.

This module never clicks a button and never presses a key such as Enter.
"""

import re
from dataclasses import dataclass, field

from playwright.sync_api import Error as PlaywrightError

from autolead.models import Blocked, Contact, Failed, Invalid

CONTACT_ROLES = ("first_name", "last_name", "full_name", "email", "phone", "message")

AUTOCOMPLETE_ROLES = {
    "given-name": "first_name",
    "family-name": "last_name",
    "name": "full_name",
    "email": "email",
    "tel": "phone",
    "tel-national": "phone",
}

# Checked in this order against label, accessible name, name, id, placeholder.
TEXT_ROLES = (
    ("email", r"e ?mail"),
    ("first_name", r"first ?name|given ?name|\bfore ?name\b|\bfname\b|^first$"),
    ("last_name", r"last ?name|surname|family ?name|\blname\b|^last$"),
    ("phone", r"phone|\bmobile\b|\btel\b|\bcell\b"),
    ("full_name", r"full ?name|your name|contact name|^name$"),
    ("message", r"message|comment|question|how can we help|\binquiry\b|\bmsg\b|\bnotes\b"),
)

SENSITIVE_PATTERN = re.compile(
    r"password|\bssn\b|social security|date of birth|birth ?date|\bdob\b|\bincome\b|salary"
    r"|credit card|card number|\bcvv\b|routing|bank account|account number"
    r"|driver'?s? licen[sc]e|passport|\btax id\b",
    re.I,
)
MARKETING_PATTERN = re.compile(
    r"subscri|newsletter|offers|promotion|marketing|\bdeals\b|updates|\bsms\b|text messages", re.I)
CONSENT_PATTERN = re.compile(
    r"agree|consent|terms|privacy|authori[sz]e|permission|contact(ed)? me|be contacted", re.I)

# Neutral choices for REQUIRED dropdowns, best first. Each entry is
# (dropdown topic, acceptable option wording). Anything else is left unfilled.
NEUTRAL_OPTIONS = (
    (r"contact (method|preference|by)|preferred contact|reach you",
     (r"^e ?mail$", r"no preference", r"^any$")),
    (r"time ?frame|when|how soon|purchase",
     (r"not sure", r"just (looking|browsing|researching)", r"undecided", r"^later$")),
    (r"", (r"no preference", r"not sure", r"prefer not to (say|answer)", r"undecided")),
)


def spaced(text: str) -> str:
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)
    return " ".join(re.sub(r"[_\-\[\].]+", " ", text).split()).rstrip(" *:?").lower()


def descriptions(info: dict) -> list[str]:
    """Texts describing a field, most reliable first."""
    return [spaced(info[key]) for key in ("label", "aria", "name", "id", "placeholder")]


def classify_field(info: dict) -> str:
    texts = descriptions(info)
    tokens = info["autocomplete"].split()
    if (
        info["type"] == "password"
        or any(t.startswith(("cc-", "bday")) or "password" in t for t in tokens)
        or any(SENSITIVE_PATTERN.search(t) for t in texts)
    ):
        return "sensitive"
    if info["tag"] == "select":
        return "dropdown"
    if info["type"] == "checkbox":
        if any(MARKETING_PATTERN.search(t) for t in texts):
            return "marketing"
        return "consent" if any(CONSENT_PATTERN.search(t) for t in texts) else "checkbox"
    if info["type"] == "radio":
        return "radio"

    for token in tokens:
        if token in AUTOCOMPLETE_ROLES:
            return AUTOCOMPLETE_ROLES[token]
    if info["type"] == "email":
        return "email"
    if info["type"] == "tel":
        return "phone"
    if info["type"] not in ("", "text"):
        return "unknown"
    for text in texts:
        for role, pattern in TEXT_ROLES:
            if re.search(pattern, text):
                return role
    return "message" if info["tag"] == "textarea" else "unknown"


def neutral_option(info: dict) -> str | None:
    """Return the value of a documented neutral option, or None."""
    topic = " ".join(descriptions(info))
    for topic_pattern, wanted in NEUTRAL_OPTIONS:
        if not re.search(topic_pattern, topic):
            continue
        for pattern in wanted:
            for option in info["options"]:
                if option["value"] and re.search(pattern, option["text"].strip().lower()):
                    return option["value"]
    return None


def display_name(info: dict) -> str:
    text = info["label"] or info["aria"] or info["placeholder"] or info["name"] or info["id"]
    return " ".join(text.split())[:80] or "(unnamed field)"


@dataclass
class Step:
    ref: str
    name: str
    role: str
    action: str  # fill, select, uncheck or skip
    value: str = ""
    required: bool = False


@dataclass
class FillPlan:
    steps: list[Step] = field(default_factory=list)
    consent_required: list[str] = field(default_factory=list)
    problems: list[tuple[str, str]] = field(default_factory=list)  # (reason, field)

    def summary(self) -> list[dict]:
        """What will happen to each field. Contains no contact values."""
        return [
            {"field": s.name, "role": s.role, "required": s.required, "action": s.action}
            for s in self.steps
        ]


def plan_fill(fields: list[dict], contact: Contact) -> FillPlan:
    """Map fields to values without touching the page."""
    plan = FillPlan()
    for info in fields:
        role = classify_field(info)
        step = Step(info["ref"], display_name(info), role, "skip", required=info["required"])
        if role in CONTACT_ROLES:
            step.action, step.value = "fill", getattr(contact, role)
        elif role in ("consent", "marketing", "checkbox"):
            if info["checked"]:
                step.action = "uncheck"  # never accept or opt in for a person
            if info["required"]:
                plan.consent_required.append(step.name)
        elif role == "dropdown" and info["required"]:
            value = neutral_option(info)
            if value is None:
                plan.problems.append(("no_neutral_dropdown_option", step.name))
            else:
                step.action, step.value = "select", value
        elif info["required"]:
            kind = "sensitive" if role == "sensitive" else "unmapped"
            plan.problems.append((f"{kind}_required_field", step.name))
        plan.steps.append(step)
    return plan


def fill_form(session, form, plan: FillPlan) -> list[str]:
    """Carry out the plan. Refuses unless the network has been cut."""
    if not (session.isolated and session.guard.sealed):
        raise Blocked("isolation_not_established")
    if plan.problems:
        raise Invalid(plan.problems[0][0])

    filled = []
    for step in plan.steps:
        if step.action == "skip":
            continue
        session.check_time()
        control = form.frame.locator(f'[data-autolead-ref="{step.ref}"]')
        try:
            if step.action == "fill":
                control.fill(step.value, timeout=3000)
            elif step.action == "select":
                control.select_option(step.value, timeout=3000)
            else:
                control.uncheck(timeout=3000)
                continue
            accepted = control.input_value(timeout=3000) == step.value
            valid = control.evaluate("e => e.validity.valid", timeout=3000)
        except PlaywrightError:
            raise Failed("field_could_not_be_filled") from None
        if not (accepted and valid):
            raise Invalid("value_not_accepted")
        filled.append(step.name)
    return filled
