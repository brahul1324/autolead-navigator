"""Decide what happened after a submission, from positive evidence only.

CONFIRMED needs all of: the submission was sent, the server answered it
successfully, and a success message appeared that was not there before.
A status code, a changed address or a clicked button never count on their own.
"""

import re
import secrets
import time
from collections import Counter
from dataclasses import dataclass, field

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Frame

from autolead.browser import Session
from autolead.models import SYNTHETIC_CONTACT, Blocked, Contact, Outcome
from autolead.safety import detect_block

SUCCESS_PATTERN = re.compile(
    r"\bthank(s| you)\b[^.!?\n]{0,60}\b(inquiry|enquiry|request|message|submission|contacting)\b"
    r"|\b(inquiry|enquiry|request|message|submission)\b[^.!?\n]{0,30}"
    r"\b(has been|was|is) (successfully )?(received|sent|submitted)\b"
    r"|\bwe(['’]ve| have)? received your (inquiry|enquiry|request|message)\b"
    r"|\b(inquiry|enquiry|request|message) (successfully )?(received|sent|submitted)\b",
    re.I,
)
# A sentence containing one of these is not a statement that it has happened.
HEDGE_PATTERN = re.compile(
    r"\b(not|never|unable|failed|cannot|can['’]t|couldn['’]t|wasn['’]t|hasn['’]t|once|when"
    r"|if|before|until|will be)\b",
    re.I,
)
REFERENCE_PATTERN = re.compile(
    r"\b(?:confirmation|reference|ticket|tracking)(?:\s+(?:number|no\.?|code|id))?"
    r"(?:\s+is)?\s*[:#]?\s*((?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{4,}"
    # A code with no digit, such as "SIM-AFAEADFF": capitals and a hyphen only, so
    # that ordinary words are not taken for one.
    r"|(?-i:[A-Z]{2,8}-[A-Z]{4,})(?![\w-]))",
    re.I,
)
ERROR_PATTERN = re.compile(
    r"\bis required\b|\binvalid\b|\bplease (enter|correct|check|provide|fill)\b"
    r"|\bcould not (accept|process|send|submit)\b|\brequired field"
    r"|\b(was|has) not (been )?(sent|received|submitted)\b",
    re.I,
)

ERROR_ELEMENTS_SCRIPT = """
() => Array.from(document.querySelectorAll(
        '[role="alert"], [class*="error" i], [aria-invalid="true"]'))
    .filter(e => e.getClientRects().length)
    .map(e => (e.innerText || '').trim())
    .filter(Boolean)
"""


@dataclass
class Observation:
    """What a person could see in one document."""

    successes: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass
class Record:
    """What the network guard saw."""

    transmitted: bool
    response_status: int | None = None
    final_status: int | None = None
    error: str | None = None
    refused: bool = False  # the page tried to send something that was not permitted


def sentences(text: str) -> list[str]:
    return [" ".join(s.split()) for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def read_text(text: str, error_texts: list[str] = ()) -> Observation:
    successes = [
        s for s in sentences(text) if SUCCESS_PATTERN.search(s) and not HEDGE_PATTERN.search(s)
    ]
    errors = [s for s in sentences(text) if ERROR_PATTERN.search(s)]
    errors += [" ".join(e.split()) for e in error_texts]
    return Observation(successes, REFERENCE_PATTERN.findall(text), list(dict.fromkeys(errors)))


def observe(frame: Frame) -> Observation:
    """Read ONE frame's document. Other frames never count: nothing connects their
    text to the submission."""
    try:
        text = frame.locator("body").inner_text(timeout=1000)
        errors = frame.evaluate(ERROR_ELEMENTS_SCRIPT)
    except PlaywrightError:
        return Observation()  # the frame is changing or gone
    return read_text(text, errors)


def mark_document(frame: Frame) -> str:
    """Tag the document holding the form, so the page that replaces it can be told
    apart from it."""
    marker = f"data-autolead-sent-{secrets.token_hex(8)}"
    try:
        frame.locator("html").evaluate(
            "(root, name) => root.setAttribute(name, '')", marker, timeout=3000)
    except PlaywrightError:
        raise Blocked("form_disappeared") from None
    return marker


def observe_landing(session: Session, frame: Frame, marker: str) -> Observation:
    """What the answer to the submission shows: nothing until the server has
    answered AND that answer has replaced the form's document. (Compatibility mode:
    a script that received the answer may redraw the same document instead.)"""
    if session.guard.final_status is None:
        return Observation()
    try:
        if not session.config.compatibility and frame.locator(f"html[{marker}]").count():
            return Observation()  # still the old document
    except PlaywrightError:
        return Observation()
    return observe(frame)


def new_items(after: list[str], before: list[str]) -> list[str]:
    """Items that appeared since before the click. Anything already there is stale."""
    return list((Counter(after) - Counter(before)).elements())


def classify(
    record: Record, before: Observation, after: Observation, invalid_fields: bool = False
) -> tuple[Outcome, str]:
    if not record.transmitted:
        # The guard is the only way out, so nothing was sent.
        if invalid_fields:
            return Outcome.VALIDATION_FAILED, "browser_validation_failed"
        if record.refused:
            return Outcome.BLOCKED, "unexpected_submission_request"
        return Outcome.ERROR, "no_submission_request"

    unconfirmed = Outcome.SUBMISSION_UNCONFIRMED
    if record.error:
        return unconfirmed, record.error
    if record.response_status in (401, 403, 429):
        return Outcome.BLOCKED, f"submission_refused_http_{record.response_status}"
    statuses = [s for s in (record.response_status, record.final_status) if s]
    if not statuses:
        return unconfirmed, "no_response"
    if max(statuses) >= 500:
        return unconfirmed, "server_error"

    successes = new_items(after.successes, before.successes)
    errors = new_items(after.errors, before.errors)
    if record.response_status in (400, 422):
        return ((Outcome.VALIDATION_FAILED, "site_rejected_input") if errors
                else (unconfirmed, "unexplained_rejection"))
    if max(statuses) >= 400:
        return unconfirmed, f"http_{max(statuses)}"
    if successes and errors:
        return unconfirmed, "conflicting_messages"
    if errors:
        return Outcome.VALIDATION_FAILED, "site_rejected_input"
    if successes:
        return Outcome.CONFIRMED, "new_success_message"
    if after.successes:
        return unconfirmed, "only_stale_success_message"
    return unconfirmed, "no_confirmation_evidence"


def record_of(guard) -> Record:
    return Record(
        transmitted=bool(guard.transmissions),
        response_status=guard.response_status,
        final_status=guard.final_status,
        error=guard.response_error,
        refused=bool(guard.refused_submissions),
    )


def redact(text: str, contact: Contact = SYNTHETIC_CONTACT) -> str:
    for value in (contact.email, contact.phone, contact.message):
        text = text.replace(value, "[redacted]")
    return text[:200]


def verify_confirmation(
    session: Session, before: Observation, frame: Frame, marker: str
) -> tuple[Outcome, str, dict]:
    """Watch the answer to the submission until it is clear or the wait runs out."""
    deadline = time.monotonic() + session.config.confirm_wait_s
    while True:
        session.pause(300)
        record = record_of(session.guard)
        after = observe_landing(session, frame, marker)
        outcome, reason = classify(record, before, after)
        settled = outcome in (Outcome.CONFIRMED, Outcome.VALIDATION_FAILED, Outcome.BLOCKED)
        if settled or record.error or time.monotonic() >= deadline:
            break

    if outcome == Outcome.CONFIRMED:
        session.pause(300)  # make sure an error does not follow the success message
        after = observe_landing(session, frame, marker)
        outcome, reason = classify(record, before, after)
    if not record.transmitted:
        outcome, reason = classify(record, before, after, invalid_fields(session))
    elif outcome == Outcome.SUBMISSION_UNCONFIRMED and detect_block(session.page):
        reason = "challenge_after_submission"

    new_references = new_items(after.references, before.references)
    contact = session.config.contact
    evidence = {
        "response_status": record.response_status,
        "final_status": record.final_status,
        "success_messages": [
            redact(s, contact) for s in new_items(after.successes, before.successes)[:3]],
        "reference": new_references[0] if new_references else None,
        "error_messages": [
            redact(s, contact) for s in new_items(after.errors, before.errors)[:5]],
    }
    return outcome, reason, evidence


def invalid_fields(session: Session) -> bool:
    for frame in session.page.frames:
        try:
            if frame.locator("[data-autolead-ref]:invalid").count():
                return True
        except PlaywrightError:
            continue
    return False
