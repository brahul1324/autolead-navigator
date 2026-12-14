"""Shared data classes, outcome states and expected failures."""

from dataclasses import asdict, dataclass, field
from enum import StrEnum


class Outcome(StrEnum):
    # Intermediate result: discovery succeeded and stopped at the vehicle page.
    # No inquiry was filled or sent.
    VEHICLE_FOUND = "VEHICLE_FOUND"
    # Intermediate results of form-test mode. Nothing was sent.
    FORM_READY = "FORM_READY"  # filled with synthetic data while offline
    CONSENT_REQUIRED = "CONSENT_REQUIRED"  # filled, but a person must accept consent

    NOT_FOUND = "NOT_FOUND"
    BLOCKED = "BLOCKED"
    VALIDATION_FAILED = "VALIDATION_FAILED"  # a field cannot be filled, or input refused
    ERROR = "ERROR"  # failed, and nothing was sent

    # Results of submission mode.
    # Sent once, and the site showed a new success message. This is the SITE'S
    # claim: it is not proof that anything was saved.
    CONFIRMED = "CONFIRMED"
    SUBMISSION_UNCONFIRMED = "SUBMISSION_UNCONFIRMED"  # may have been sent; do not retry

    DRY_RUN = "DRY_RUN"  # reserved; never produced


@dataclass(frozen=True)
class Candidate:
    """A link that might lead to new-vehicle inventory."""

    url: str
    text: str
    score: int


@dataclass(frozen=True)
class Vehicle:
    url: str
    title: str


@dataclass(frozen=True)
class Contact:
    first_name: str
    last_name: str
    email: str
    phone: str
    message: str

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


# Fixed and fictional. Form-test mode never uses any other contact details.
SYNTHETIC_CONTACT = Contact(
    first_name="Test",
    last_name="Lead",
    email="test.lead@example.com",
    phone="2025550100",
    message="TEST LEAD - Technical assignment testing only. Please disregard.",
)


@dataclass
class RunResult:
    start_url: str
    mode: str = "discovery"  # or "form_test" or "submit_local"
    # "external" for a site beyond this computer (switched off, see scope.py).
    environment: str = "local-simulated"
    real_dealership_submission: bool = False
    outcome: Outcome = Outcome.ERROR
    reason: str = "not_run"
    inventory_url: str | None = None
    vehicle_url: str | None = None
    vehicle_title: str | None = None
    # Progress through the form steps, in order.
    stages: list[str] = field(default_factory=list)
    form_location: str | None = None  # inline, modal or iframe
    field_mapping: list[dict] = field(default_factory=list)  # no values, only roles
    filled_fields: list[str] = field(default_factory=list)
    consent_required: list[str] = field(default_factory=list)
    isolation: dict | None = None
    submission_attempts: int = 0  # clicks on a submit button: never more than 1
    # Four different things, each stronger than the one before:
    requests_transmitted: int = 0  # 1. transmission attempted (never more than 1)
    http_response_received: bool = False  # 2. some HTTP answer to it arrived
    site_acknowledged: bool = False  # 3. the site SHOWED a success message
    # 4. proof from the receiving side. The tool has no way to get it.
    receiver_receipt: str = "not_verified"
    duplicate_requests_blocked: int = 0
    submitted: bool = False  # True if a submission may have reached the server
    confirmation: dict | None = None  # evidence gathered after submitting
    visited: list[str] = field(default_factory=list)
    blocked_requests: list[str] = field(default_factory=list)
    duration_s: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


class StopRun(Exception):
    """An expected reason to end the run. `reason` is a short code."""

    outcome = Outcome.ERROR

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class NotFound(StopRun):
    outcome = Outcome.NOT_FOUND


class Blocked(StopRun):
    outcome = Outcome.BLOCKED


class Invalid(StopRun):
    outcome = Outcome.VALIDATION_FAILED


class NeedsConsent(StopRun):
    outcome = Outcome.CONSENT_REQUIRED


class Failed(StopRun):
    outcome = Outcome.ERROR
