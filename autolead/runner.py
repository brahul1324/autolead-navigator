"""Run the steps in order and turn every ending into a result."""

import logging
import re
import time

from playwright.sync_api import Error as PlaywrightError

from autolead.browser import NetworkGuard, Session, open_browser
from autolead.config import Config
from autolead.confirm import mark_document, observe, verify_confirmation
from autolead.contact import contact_problems
from autolead.discovery import check_page, find_inventory
from autolead.filling import FillPlan, fill_form, plan_fill
from autolead.forms import InquiryForm, find_inquiry_form, trusted_form
from autolead.identifiers import vehicle_facts
from autolead.ledger import SESSION_NAME, Duplicate, Ledger, duplicate_keys
from autolead.models import (
    Blocked,
    Invalid,
    NeedsConsent,
    NotFound,
    Outcome,
    RunResult,
    StopRun,
    Vehicle,
)
from autolead.safety import (
    authorize_fill,
    authorize_form_origins,
    authorize_submission,
    authorize_target,
    is_external,
    parse_origin,
    redact_url,
)
from autolead.submit import (
    SubmissionGuard,
    lock_network,
    prepare_submission,
    record_form,
    submit_once,
)
from autolead.trace import Trace, utc_now
from autolead.vehicles import is_details_page_for

MAX_VEHICLES_TRIED = 3

log = logging.getLogger("autolead")


def wait_for_details(session: Session, vehicle: Vehicle) -> bool:
    """Check the page, giving scripts time to draw it."""
    deadline = time.monotonic() + session.config.content_wait_s
    while True:
        session.pause(300)
        check_page(session)
        if is_details_page_for(session, vehicle):
            return True
        if time.monotonic() >= deadline:
            return False
        session.check_time()


def open_vehicle(session: Session, vehicles: list[Vehicle], result: RunResult) -> Vehicle:
    """Open vehicles in order until one details page checks out."""
    for vehicle in vehicles[:MAX_VEHICLES_TRIED]:
        log.info("Opening vehicle: %s", vehicle.title)
        status = session.goto(vehicle.url)
        # Record where we are first, so a blocked page is still reported.
        result.vehicle_url, result.vehicle_title = session.page.url, vehicle.title
        check_page(session, status)
        if status >= 400:
            session.trace.event("vehicle_rejected", url=vehicle.url, reason=f"http_{status}")
            continue
        if wait_for_details(session, vehicle):
            session.trace.event(
                "vehicle_selected", title=vehicle.title, url=session.page.url,
                why="first listed new vehicle whose details page names it")
            return vehicle
        session.trace.event("vehicle_rejected", url=vehicle.url, reason="page_does_not_match")
    result.vehicle_url = result.vehicle_title = None
    raise NotFound("vehicle_details_not_verified")


def discover(session: Session, url: str, result: RunResult) -> tuple[Vehicle, list[Vehicle]]:
    """Returns the selected vehicle, and every new vehicle that was listed."""
    with session.trace.stage("inventory_discovery"):
        result.inventory_url, vehicles = find_inventory(session, url)
        log.info("Inventory page: %s (%d new vehicles)", result.inventory_url, len(vehicles))
    with session.trace.stage("vehicle_selection"):
        vehicle = open_vehicle(session, vehicles, result)
    # Discovery ends here. No form is touched.
    result.outcome, result.reason = Outcome.VEHICLE_FOUND, "details_page_verified"
    if session.trace.want_screenshot:
        take_screenshot(session)
    return vehicle, vehicles


def take_screenshot(session: Session) -> None:
    """Picture of the vehicle page. Only ever taken before anything is typed."""
    try:
        session.trace.screenshot = session.page.screenshot(
            mask=[session.page.locator("input, textarea, select")], timeout=5000)
    except PlaywrightError:
        session.trace.event("screenshot_failed", level="warning")


def prepare_form(session: Session, result: RunResult) -> tuple[InquiryForm, FillPlan]:
    """Detect the inquiry form and decide what goes where. Nothing is typed."""
    with session.trace.stage("form_detection"):
        title = result.vehicle_title or ""
        form = find_inquiry_form(session, title)
        check_page(session)  # a pop-up may contain a CAPTCHA
        form = trusted_form(session, form, title)
        result.form_location = form.location
        result.stages.append("form_detected")
        log.info("Inquiry form found (%s)", form.location)
        session.trace.event("inquiry_form_selected", location=form.location, score=form.score,
                            why="clearly the best-scoring contact form on the page")

    with session.trace.stage("field_mapping"):
        plan = plan_fill(form.fields, session.config.contact)
        result.field_mapping = plan.summary()
        result.consent_required = list(plan.consent_required)
        result.stages.append("fields_mapped")
    return form, plan


def test_form(session: Session, result: RunResult) -> None:
    """Detect, map, cut the network, then fill. Never submits."""
    form, plan = prepare_form(session, result)
    with session.trace.stage("eligibility_check"):
        authorize_fill(form.frame.url, session.config)
        if plan.problems:
            raise Invalid(plan.problems[0][0])  # nothing has been typed

    with session.trace.stage("network_isolation"):
        session.isolate()  # raises Blocked, so nothing is typed unless this works
        result.stages.append("network_isolated")
    log.info("Network cut. Filling synthetic data.")
    try:
        with session.trace.stage("form_filling"):
            result.filled_fields = fill_form(session, form, plan)
            result.stages.append("filled_offline")
            session.pause(500)  # let any reaction to typing happen (and be refused)
    finally:
        result.isolation = isolation_report(session)

    if plan.consent_required:
        result.outcome, result.reason = Outcome.CONSENT_REQUIRED, "mandatory_consent_not_accepted"
    else:
        result.outcome, result.reason = Outcome.FORM_READY, "filled_offline_not_submitted"


def submit_inquiry(
    session: Session, url: str, vehicle: Vehicle, listed: list[Vehicle], result: RunResult
) -> None:
    """Fill with the network locked, verify, send once, and look for confirmation."""
    trace, config = session.trace, session.config
    # What is known about the vehicle, read before the form is touched.
    try:
        page_text = session.page.locator("body").inner_text(timeout=3000)
    except PlaywrightError:
        page_text = ""  # nothing to corroborate against: hidden fields are refused
    others = tuple(v.title for v in listed if v.url != vehicle.url)
    other_urls = tuple(v.url for v in listed if v.url != vehicle.url)
    facts = vehicle_facts(vehicle.url, page_text, vehicle.title, others, other_urls)
    form, plan = prepare_form(session, result)
    with trace.stage("eligibility_check"):
        authorize_fill(form.frame.url, config)
        if plan.consent_required:
            raise NeedsConsent("mandatory_consent_not_accepted")  # nothing typed or sent
        if plan.problems:
            raise Invalid(plan.problems[0][0])

    with trace.stage("network_lock"):
        lock_network(session)
        result.stages.append("network_locked")
    ledger = Ledger(config.ledger_path)
    reserved = False
    prevented = 0
    try:
        with trace.stage("form_filling"):
            baseline = record_form(session, form, plan)  # before anything is typed
            result.filled_fields = fill_form(session, form, plan)
            result.stages.append("filled_while_locked")
            session.pause(500)
            check_page(session)  # a challenge may appear while typing
        with trace.stage("submission_verification"):
            prepared = prepare_submission(session, form, plan, baseline, facts)
            result.stages.append("submission_verified")
            before = observe(form.frame)
            marker = mark_document(form.frame)
            # Count now: submitting may load a new page, which resets the counter.
            prevented = isolation_report(session)["submissions_prevented"]
        with trace.stage("duplicate_check"):
            reserve(ledger, trace, config, url, prepared.permit.url)
            reserved = True
        with trace.stage("submission"):
            log.info("Submitting once.")
            submit_once(session, prepared)
            result.stages.append("submit_clicked")
        with trace.stage("confirmation"):
            result.outcome, result.reason, result.confirmation = verify_confirmation(
                session, before, form.frame, marker)
    finally:
        session.guard.seal()  # nothing can be sent from here on
        record_submission(session, result)
        if reserved:
            settle(ledger, trace, session.guard, result.outcome)
        result.isolation = isolation_report(session)
        result.isolation["submissions_prevented"] = max(
            prevented, result.isolation["submissions_prevented"])


def reserve(ledger: Ledger, trace: Trace, config: Config, url: str, destination: str) -> None:
    """Claim this inquiry in the ledger BEFORE sending. Raise Blocked if not possible."""
    # A new --test-session name repeats a local practice run. It must never permit
    # a second inquiry to a real site, so every external run shares one name.
    name = "external" if is_external(parse_origin(url)) else config.test_session
    keys = duplicate_keys(name, config.contact.email, url, destination)
    protection = {"test_session": config.test_session}
    try:
        ledger.reserve(keys, trace.execution_id, config.test_session)
    except Duplicate as duplicate:
        trace.duplicate_protection = protection | {
            "status": "duplicate_prevented",
            "previous_state": duplicate.previous_state,
            "previous_execution_id": duplicate.previous_execution_id,
        }
        raise
    except Blocked:
        trace.duplicate_protection = protection | {"status": "ledger_unavailable"}
        raise
    trace.duplicate_protection = protection | {"status": "reserved"}


def settle(ledger: Ledger, trace: Trace, guard: SubmissionGuard, outcome: Outcome) -> None:
    """Record how a reserved submission ended. Once anything was sent, it stays on record.

    Even "rejected" (HTTP 400 or 422) is only the site's word: it may have saved
    the inquiry first, so releasing it could let a later run create a duplicate.
    """
    try:
        if not guard.transmissions:
            ledger.release(trace.execution_id)
            status = "released_nothing_sent"
        else:
            status = "confirmed" if outcome == Outcome.CONFIRMED else "unconfirmed"
            ledger.finish(trace.execution_id, status)
    except Blocked:
        # The reservation is still there, so the inquiry stays blocked.
        status = "update_failed_reservation_kept"
        log.warning("Could not update the submission ledger.")
    trace.duplicate_protection["status"] = status
    trace.event("ledger_updated", status=status)


def record_submission(session: Session, result: RunResult) -> None:
    guard = session.guard
    result.submission_attempts = guard.clicks
    result.requests_transmitted = guard.transmissions
    result.duplicate_requests_blocked = guard.duplicates_blocked
    result.submitted = bool(guard.transmissions)
    # Receipt is never claimed here: see RunResult.receiver_receipt.
    result.http_response_received = guard.response_status is not None
    result.site_acknowledged = bool(guard.transmissions) and result.outcome == Outcome.CONFIRMED


def isolation_report(session: Session) -> dict:
    prevented = 0
    for frame in session.page.frames:
        try:
            prevented += frame.evaluate("() => window.__autoleadPrevented || 0")
        except PlaywrightError:
            pass
    return {
        "verified": session.isolated,
        # Includes the tool's own verification request.
        "requests_refused": list(session.guard.blocked_after_seal),
        "submissions_prevented": prevented,
    }


def check_request(url: str, config: Config):
    """Everything that can be refused before a browser exists. Returns the origin."""
    if (config.submit_local, config.submit_external, config.form_test).count(True) > 1:
        raise Blocked("conflicting_modes")
    approved = (config.scope.contact_email, config.scope.contact_phone) if config.scope else ()
    unsafe = contact_problems(config.contact, *approved)
    if unsafe:
        raise Blocked(f"unsafe_contact_details: {', '.join(unsafe)}")
    if not SESSION_NAME.fullmatch(config.test_session):
        raise Blocked("invalid_test_session")
    origin = authorize_target(url, config)  # before any browser or network use
    authorize_form_origins(config, origin)
    external = is_external(origin)
    if config.submit_local and external:
        raise Blocked("external_site_needs_submit_external")
    if config.submit_external and not external:
        raise Blocked("local_site_needs_submit_local")
    if external and (config.form_test or config.submit_external):
        authorize_fill(url, config)
        require_approved_contact(config)
    if config.submitting:
        authorize_submission(origin, config)
    return origin


def require_approved_contact(config: Config) -> None:
    """Only the test email and phone named in the scope file may reach a real site."""
    email, phone = config.scope.contact_email, config.scope.contact_phone
    digits = re.compile(r"\D")
    if not (email and phone
            and config.contact.email.lower() == email.lower()
            and digits.sub("", config.contact.phone) == digits.sub("", phone)):
        raise Blocked("contact_not_approved")


def run(url: str, config: Config, trace: Trace | None = None) -> RunResult:
    trace = trace or Trace()
    started = time.monotonic()
    mode = "submit_local" if config.submit_local else (
        "submit_external" if config.submit_external else (
            "form_test" if config.form_test else "discovery"))
    result = RunResult(start_url=redact_url(url), mode=mode)
    try:
        with trace.stage("authorization"):
            origin = check_request(url, config)
        if is_external(origin):
            result.environment = "external"
        guard_type = SubmissionGuard if config.submitting else NetworkGuard
        with open_browser(config, origin, guard_type) as session:
            session.trace = trace
            try:
                vehicle, listed = discover(session, url, result)
                if config.form_test:
                    # Not a finished result until the form steps succeed.
                    result.outcome, result.reason = Outcome.ERROR, "form_test_incomplete"
                    test_form(session, result)
                elif config.submitting:
                    result.outcome, result.reason = Outcome.ERROR, "submission_incomplete"
                    submit_inquiry(session, url, vehicle, listed, result)
            finally:
                result.visited = list(session.visited)
                result.blocked_requests = list(session.guard.blocked)
        # The browser has now been closed and discarded.
    except StopRun as stop:
        result.outcome, result.reason = stop.outcome, stop.reason
    except PlaywrightError as error:
        log.debug("Browser error", exc_info=True)
        result.outcome, result.reason = Outcome.ERROR, f"browser_error: {type(error).__name__}"
    except Exception as error:  # one site must never crash a batch
        log.debug("Unexpected error", exc_info=True)
        result.outcome, result.reason = Outcome.ERROR, f"unexpected: {type(error).__name__}"
    # If something may have been sent and no verdict was reached, never call it
    # an ordinary error: someone rerunning it could create a duplicate.
    if result.requests_transmitted and result.confirmation is None:
        result.outcome = Outcome.SUBMISSION_UNCONFIRMED
        result.reason = f"failure_after_transmission ({result.reason})"
    result.duration_s = round(time.monotonic() - started, 2)
    trace.finished_at = utc_now()
    # True once an inquiry may have left this computer.
    result.real_dealership_submission = (
        result.environment == "external" and bool(result.requests_transmitted))
    return result
