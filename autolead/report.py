"""Save one JSON report and one log per run, and the CSV summary.

Folder layout:
    executions/<id>.json   one full report per run
    logs/<id>.jsonl        one event per line
    screenshots/<id>.png   vehicle page, taken before anything was typed
    executions.csv         one row per run, rebuilt from the JSON files
    dashboard.html         built by dashboard.py
"""

import csv
import io
import json
import os
import tempfile
import time
from pathlib import Path

from autolead.config import Config
from autolead.models import SYNTHETIC_CONTACT, Outcome, RunResult
from autolead.redact import scrub_tree
from autolead.trace import EXECUTION_ID, Trace

SCHEMA_VERSION = 1
MARKER = ".autolead-reports"
SUBFOLDERS = ("executions", "logs", "screenshots")

SUCCESS_OUTCOMES = {Outcome.VEHICLE_FOUND, Outcome.FORM_READY, Outcome.CONFIRMED}

DIAGNOSTICS = {
    "authorization": "Check the --authorize and --authorize-submit values (host and port), "
                     "or for an external site the --scope file and the reason shown.",
    "configuration": "Fix the command options or TEST_ settings, then run again.",
    "bot_protection": "The site is keeping automation out. Do not bypass it.",
    "consent": "A person must read and accept the consent. The tool will not do it.",
    "discovery": "No new vehicle was found. Check the start address and see the log "
                 "for the links that were considered.",
    "form_detection": "No single clear inquiry form was found on the vehicle page.",
    "validation": "A value could not be filled or was rejected. See the field mapping.",
    "safety_block": "The form did something the tool does not allow. Review it by hand.",
    "duplicate_protection": "This inquiry was already sent or its result is unknown. "
                            "Check with the dealership. For a repeated simulator test, "
                            "use a new --test-session name.",
    "ledger": "The submission ledger could not be used, so nothing was sent.",
    "uncertain_submission": "The inquiry may have been received. Do NOT run it again "
                            "until you have checked.",
    "connectivity": "A page did not load in time. Check that the site is running.",
    "internal_error": "Unexpected failure. Run again with --verbose and see the log.",
}

CONFIGURATION_REASONS = {
    "invalid_url", "unsupported_scheme", "embedded_credentials", "conflicting_modes",
    "unsafe_contact_details", "invalid_test_session",
}


class ReportError(Exception):
    pass


def categorize(outcome: str, reason: str) -> str | None:
    """Group a failure. Successful outcomes have no category."""
    if outcome in SUCCESS_OUTCOMES:
        return None
    code = reason.split(":")[0].strip()
    if outcome == Outcome.SUBMISSION_UNCONFIRMED:
        return "uncertain_submission"
    if outcome == Outcome.CONSENT_REQUIRED:
        return "consent"
    if outcome == Outcome.VALIDATION_FAILED:
        return "validation"
    if outcome == Outcome.NOT_FOUND:
        return "form_detection" if "form" in code else "discovery"
    if code == "duplicate_submission_prevented":
        return "duplicate_protection"
    if code == "ledger_unavailable":
        return "ledger"
    if code in ("unauthorized_host", "external_host_not_allowed", "submission_not_authorized",
                "external_access_disabled", "host_not_in_scope", "https_required",
                "port_not_authorized", "browse_not_permitted", "fill_not_permitted",
                "submit_not_permitted", "contact_not_approved", "destination_not_public",
                "certificate_invalid", "certificate_checking_disabled"):
        return "authorization"
    if code in CONFIGURATION_REASONS:
        return "configuration"
    if code in ("captcha", "access_denied") or "http_4" in code:
        return "bot_protection"
    if outcome == Outcome.BLOCKED:
        return "safety_block"
    if code in ("page_timeout", "run_timeout", "navigation_failed", "too_many_redirects"):
        return "connectivity"
    return "internal_error"


def build_record(result: RunResult, trace: Trace, config: Config, exit_code: int) -> dict:
    """Turn a finished run into a cleaned report. Contains no contact values."""
    category = categorize(result.outcome, result.reason)
    isolation = result.isolation or {}
    record = {
        "schema_version": SCHEMA_VERSION,
        "execution_id": trace.execution_id,
        "started_at": trace.started_at,
        "finished_at": trace.finished_at,
        "duration_s": result.duration_s,
        "environment": result.environment,
        "mode": result.mode,
        "real_dealership_submission": result.real_dealership_submission,
        "outcome": str(result.outcome),
        "reason": result.reason,
        "exit_code": exit_code,
        "failure": category and {"category": category, "diagnostic": DIAGNOSTICS[category]},
        "target": {"start_url": result.start_url},
        "stages": trace.stages,
        "discovery": {
            "inventory_url": result.inventory_url,
            "vehicle_url": result.vehicle_url,
            "vehicle_title": result.vehicle_title,
            "pages_visited": len(result.visited),
        },
        "form": {
            "location": result.form_location,
            "field_mapping": result.field_mapping,
            "filled_field_count": len(result.filled_fields),
            "consent_required": result.consent_required,
        },
        "submission": {
            "attempts": result.submission_attempts,
            "requests_transmitted": result.requests_transmitted,
            "may_have_been_received": result.submitted,
            "transmission_attempted": bool(result.requests_transmitted),
            "http_response_received": result.http_response_received,
            "site_acknowledged": result.site_acknowledged,
            "receiver_receipt": result.receiver_receipt,
            "confirmation": result.confirmation,
        },
        "safety": {
            "isolation_verified": isolation.get("verified"),
            "requests_refused_while_locked": len(isolation.get("requests_refused", [])),
            "self_submissions_prevented": isolation.get("submissions_prevented", 0),
            "requests_blocked_while_browsing": len(result.blocked_requests),
        },
        "duplicate_protection": {
            **trace.duplicate_protection,
            "repeat_requests_blocked": result.duplicate_requests_blocked,
        },
        "contact_source": "default" if config.contact == SYNTHETIC_CONTACT else "configured",
        "artifacts": {
            "json": f"executions/{trace.execution_id}.json",
            "log": f"logs/{trace.execution_id}.jsonl",
            "screenshot": (
                f"screenshots/{trace.execution_id}.png" if trace.screenshot else None),
        },
    }
    return scrub_tree(record, config.contact)


# --- Files -------------------------------------------------------------------


def atomic_write(path: Path, data: bytes) -> None:
    """Write completely or not at all, so no half-written report is ever seen."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        for attempt in range(5):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:  # Windows: someone has the old file open
                if attempt == 4:
                    raise
                time.sleep(0.1)
    finally:
        Path(temporary).unlink(missing_ok=True)


class ReportFolder:
    """A folder that holds reports and nothing else."""

    def __init__(self, path: str | Path):
        self.root = Path(path).resolve()

    def prepare(self) -> None:
        """Create the folder. Refuse one that already holds other files."""
        try:
            if self.root.exists():
                if not self.root.is_dir():
                    raise ReportError(f"{self.root} is a file, not a folder")
                if any(self.root.iterdir()) and not (self.root / MARKER).is_file():
                    raise ReportError(
                        f"{self.root} already has other files in it; choose an empty folder")
            self.root.mkdir(parents=True, exist_ok=True)
            atomic_write(self.root / MARKER, b"AutoLead Navigator reports\n")
            atomic_write(self.root / ".gitignore", b"*\n")  # never committed
            for name in SUBFOLDERS:
                self.path(name).mkdir(exist_ok=True)
        except OSError as error:
            raise ReportError(f"cannot use {self.root}: {type(error).__name__}") from None

    def path(self, *parts: str) -> Path:
        """A path that is certainly inside the report folder."""
        path = self.root.joinpath(*parts).resolve()
        if path != self.root and not path.is_relative_to(self.root):
            raise ReportError("path leaves the report folder")
        return path

    def artifact(self, subfolder: str, execution_id: str, suffix: str) -> Path:
        if subfolder not in SUBFOLDERS or not EXECUTION_ID.fullmatch(execution_id):
            raise ReportError("invalid artifact name")
        return self.path(subfolder, execution_id + suffix)


def write_execution(
    folder: ReportFolder, result: RunResult, trace: Trace, config: Config, exit_code: int
) -> Path:
    """Save the log, screenshot and JSON report of one run."""
    record = build_record(result, trace, config, exit_code)
    events = [*trace.events, {
        "time": trace.finished_at, "level": "warning" if record["failure"] else "info",
        "stage": None, "event": "run_finished",
        "details": {"outcome": record["outcome"], "reason": record["reason"],
                    **(record["failure"] or {})},
    }]
    lines = [
        json.dumps({"execution_id": trace.execution_id, **scrub_tree(event, config.contact)})
        for event in events
    ]
    execution_id = trace.execution_id
    atomic_write(folder.artifact("logs", execution_id, ".jsonl"),
                 ("\n".join(lines) + "\n").encode())
    if trace.screenshot:
        atomic_write(folder.artifact("screenshots", execution_id, ".png"), trace.screenshot)
    path = folder.artifact("executions", execution_id, ".json")
    atomic_write(path, json.dumps(record, indent=2).encode())
    return path


def is_valid_record(record) -> bool:
    """Enough structure to be counted. Damaged or foreign files are not."""
    try:
        return (
            record["schema_version"] == SCHEMA_VERSION
            and bool(EXECUTION_ID.fullmatch(record["execution_id"]))
            and record["outcome"] in set(Outcome)
            and record["mode"] in ("discovery", "form_test", "submit_local")
            and isinstance(record["environment"], str)
            and isinstance(record["duration_s"], (int, float))
            and isinstance(record["submission"]["attempts"], int)
            and isinstance(record["submission"]["requests_transmitted"], int)
            and isinstance(record["stages"], list)
            and all(isinstance(stage, dict) for stage in record["stages"])
            and (record["failure"] is None or isinstance(record["failure"]["category"], str))
            and isinstance(record["submission"].get("confirmation") or {}, dict)
            and all(isinstance(record[key], dict) for key in
                    ("target", "discovery", "form", "safety", "duplicate_protection"))
        )
    except (KeyError, TypeError):
        return False


def load_records(folder: ReportFolder) -> tuple[list[dict], int]:
    """All readable reports, oldest first, plus how many files were unreadable."""
    records, unreadable = [], 0
    for path in sorted(folder.path("executions").glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            record = None
        if is_valid_record(record) and record["execution_id"] == path.stem:
            records.append(record)
        else:
            unreadable += 1
    records.sort(key=lambda r: (str(r.get("started_at")), r["execution_id"]))
    return records, unreadable


# --- CSV ---------------------------------------------------------------------

FORMULA_STARTS = ("=", "+", "-", "@", "＝", "＋", "－", "＠")

CSV_COLUMNS = {
    "execution_id": lambda r: r["execution_id"],
    "started_at": lambda r: r.get("started_at"),
    "finished_at": lambda r: r.get("finished_at"),
    "duration_s": lambda r: r["duration_s"],
    "environment": lambda r: r["environment"],
    "mode": lambda r: r["mode"],
    "outcome": lambda r: r["outcome"],
    "reason": lambda r: r.get("reason"),
    "failure_category": lambda r: (r.get("failure") or {}).get("category"),
    "submission_attempts": lambda r: r["submission"]["attempts"],
    "requests_transmitted": lambda r: r["submission"]["requests_transmitted"],
    "http_response_received": lambda r: r["submission"].get("http_response_received"),
    "site_acknowledged": lambda r: r["submission"].get("site_acknowledged"),
    "receiver_receipt": lambda r: r["submission"].get("receiver_receipt"),
    "repeat_requests_blocked": lambda r: r["duplicate_protection"].get("repeat_requests_blocked"),
    "duplicate_protection": lambda r: r["duplicate_protection"].get("status"),
    "confirmation_reference": lambda r: (
        r["submission"].get("confirmation") or {}).get("reference"),
    "vehicle_title": lambda r: r["discovery"].get("vehicle_title"),
    "vehicle_url": lambda r: r["discovery"].get("vehicle_url"),
    "start_url": lambda r: r["target"].get("start_url"),
    "real_dealership_submission": lambda r: r.get("real_dealership_submission"),
}


def csv_safe(value) -> str | int | float:
    """Stop a spreadsheet from running website text as a formula."""
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    text = str(value).replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return "'" + text if text.lstrip().startswith(FORMULA_STARTS) else text


def csv_bytes(records: list[dict]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(CSV_COLUMNS)
    for record in records:
        writer.writerow(csv_safe(get(record)) for get in CSV_COLUMNS.values())
    return output.getvalue().encode("utf-8-sig")  # the marker helps Excel
