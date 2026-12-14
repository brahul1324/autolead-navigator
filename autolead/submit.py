"""Controlled submission. This is the only code that clicks a submit button.

Two modes. Order of events in both:
  1. lock     - every request is refused
  2. snapshot - the form is recorded, then synthetic data is typed
  3. verify   - destination, method, contents and button are checked
  4. permit   - ONE request matching what was verified may leave
  5. click    - once

STRICT (the default). Between 2 and 3 the page's JavaScript is switched off for
good (freeze.py), a form with any script taking part in submitting is refused, and
only a form navigation made by the browser itself can use the permit. A request
made by a script (fetch, XHR, beacon or a worker) is never let through.

COMPATIBILITY. Page scripts keep running, so forms sent by JavaScript, and pages
with click handlers, work. Who made a request is then NOT proven. What is bounded
instead: the guard permits one POST, to the verified address, from the verified
frame, whose body holds exactly the verified fields (URL-encoded, nothing added,
nothing missing) and whose headers are ordinary or a recognised anti-forgery
header. Anything else the page sends is refused.

In both modes what is sent is rebuilt by this module from the verified values; the
browser's own bytes and headers are checked, then thrown away.

The browser still has no network of its own, so nothing can send data before or
after the submission. Each run sends at most once; the ledger covers later runs.
"""

import re
import secrets
from dataclasses import dataclass
from urllib.parse import parse_qsl, urldefrag, urlencode, urlsplit

from playwright.sync_api import CDPSession, Frame, Locator, Request, Route
from playwright.sync_api import Error as PlaywrightError

from autolead.browser import MAX_REDIRECTS, NetworkGuard, Session, no_submit_script
from autolead.config import Config
from autolead.filling import FillPlan
from autolead.forms import InquiryForm
from autolead.freeze import INLINE_HANDLER_RUNS, freeze_scripts, script_handlers
from autolead.identifiers import NOTHING_KNOWN, VehicleFacts
from autolead.models import Blocked, Invalid
from autolead.payload import authorized_fields, authorized_submitter, snapshot_form
from autolead.safety import BadRedirect, authorize_submission, parse_origin, redirect_target
from autolead.trusted import run_isolated

URLENCODED = "application/x-www-form-urlencoded"
CONTENT_TYPE = re.compile(rf"{URLENCODED}(\s*;\s*charset=utf-8)?", re.I)
# Headers a browser puts on a form submission. Anything else is unexpected.
BROWSER_HEADERS = frozenset({
    "accept", "accept-encoding", "accept-language", "cache-control", "content-length",
    "content-type", "origin", "pragma", "referer", "sec-ch-ua", "sec-ch-ua-mobile",
    "sec-ch-ua-platform", "sec-fetch-dest", "sec-fetch-mode", "sec-fetch-site",
    "sec-fetch-user", "upgrade-insecure-requests", "user-agent",
})
ACCEPT = "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8"
# Compatibility mode: what a script may add to its own request. An anti-forgery
# header must hold an opaque value; X-Requested-With only the usual one.
# The browser's own Cookie header is allowed in compatibility mode only, and never
# forwarded: the tool's own cookie jar, filled by the site's Set-Cookie headers,
# supplies the cookies.
COMPAT_HEADERS = frozenset({"cookie"})
SCRIPT_HEADERS = frozenset({
    "x-requested-with", "x-csrf-token", "x-xsrf-token", "csrf-token", "x-csrftoken"})
HEADER_TOKEN = re.compile(r"[A-Za-z0-9+/=_.:-]{8,512}")

INSPECT_SCRIPT = r"""
control => {
    const form = control.closest('form');
    if (!form) return null;
    const attr = (el, name) => el.getAttribute(name) || '';
    const buttons = Array.from(form.querySelectorAll(
        'button:not([type]), button[type="submit"], input[type="submit"], input[type="image"]'))
        .filter(b => b.getClientRects().length && !b.disabled);
    buttons.forEach((b, i) => b.setAttribute('data-autolead-submit', String(i)));
    const url = new URL(attr(form, 'action') || location.href, document.baseURI);
    url.hash = '';
    const controls = Array.from(form.querySelectorAll('input, select, textarea'));
    const values = {};
    controls.forEach(c => {
        const ref = c.getAttribute('data-autolead-ref');
        if (ref) values[ref] = c.type === 'checkbox' ? String(c.checked) : c.value;
    });
    return {
        action: url.href,
        method: attr(form, 'method').toLowerCase() || 'get',
        enctype: attr(form, 'enctype').toLowerCase(),
        target: attr(form, 'target'),
        buttons: buttons.map(b => ({
            type: b.type,
            name: attr(b, 'name'),
            value: attr(b, 'value'),
            overrides: ['formaction', 'formmethod', 'formenctype', 'formtarget']
                .filter(a => b.hasAttribute(a)),
        })),
        invalid: Array.from(form.elements).filter(e => e.willValidate && !e.validity.valid).length,
        ticked: controls.filter(c => c.type === 'checkbox' && c.checked).length,
        files: controls.filter(c => c.type === 'file').length,
        values,
        data: Array.from(new FormData(form)).map(([k, v]) => [k, String(v)]),
    };
}
"""


def script_headers_ok(headers: dict) -> bool:
    return all(
        headers[name] == "XMLHttpRequest" if name == "x-requested-with"
        else bool(HEADER_TOKEN.fullmatch(headers[name]))
        for name in SCRIPT_HEADERS & set(headers))


def headers_allowed(
    headers: dict, origin: str, referers: tuple[str, ...], scripted: bool = False,
    compat: bool = False,
) -> bool:
    """True if there is no unusual header and none of the usual ones was bent.
    `scripted` also allows the recognised headers of a script's own request."""
    allowed = BROWSER_HEADERS | SCRIPT_HEADERS if scripted else BROWSER_HEADERS
    if compat:
        allowed = allowed | COMPAT_HEADERS
    return (
        set(headers) <= allowed
        and (not scripted or script_headers_ok(headers))
        and bool(CONTENT_TYPE.fullmatch(headers.get("content-type", "")))
        and headers.get("origin", origin) in (origin, "null")
        and headers.get("referer", referers[0]) in referers
    )


def encode_body(fields, submitter=None) -> bytes:
    """The bytes that are sent, written from the verified values."""
    pairs = [*fields, submitter] if submitter else list(fields)
    return urlencode(
        [(key, value.replace("\r\n", "\n").replace("\n", "\r\n")) for key, value in pairs]
    ).encode("ascii")


def body_matches(body: str | None, expected, submitter=None) -> bool:
    """True if a request body holds exactly the verified fields and values,
    including the submit button's own pair when it has one."""
    def tidy(pairs):
        return sorted((key, value.replace("\r\n", "\n")) for key, value in pairs)

    wanted = [*expected, submitter] if submitter else expected
    return tidy(parse_qsl(body or "", keep_blank_values=True)) == tidy(wanted)


@dataclass(frozen=True)
class Permit:
    """Permission for one form submission: this address, this frame, this content."""

    url: str
    frame: Frame
    fields: tuple[tuple[str, str], ...]
    submitter: tuple[str, str] | None
    timeout_ms: float
    origin: str  # the Origin header, as a browser writes it
    referers: tuple[str, ...]  # acceptable Referer headers
    scripted: bool = False  # compatibility mode: a script's fetch or XHR may also use it

    def matches(self, request: Request) -> bool:
        if (
            request.method != "POST"
            or request.redirected_from is not None
            or request.url != self.url
            or request.frame != self.frame
        ):
            return False
        # Strict mode: only the browser can make a navigation; fetch, XHR, beacons
        # and workers cannot.
        navigation = request.is_navigation_request() and request.resource_type == "document"
        if not navigation and not (self.scripted and request.resource_type in ("fetch", "xhr")):
            return False
        return (
            headers_allowed(request.headers, self.origin, self.referers,
                            self.scripted and not navigation, compat=self.scripted)
            and body_matches(request.post_data, self.fields, self.submitter)
        )


class SubmissionGuard(NetworkGuard):
    """Network guard for submission mode. Form tests never use this class."""

    def __init__(self, *args):
        super().__init__(*args)
        self.release_name = f"__autoleadRelease{secrets.token_hex(8)}"
        self._locked = False
        self._permit: Permit | None = None
        self.frozen: CDPSession | None = None  # set once page scripts are off
        self.clicks = 0
        self.transmissions = 0
        self.duplicates_blocked = 0
        self.refused_submissions: list[str] = []
        self.response_status: int | None = None  # answer to the submission itself
        self.final_status: int | None = None  # after following redirects
        self.response_error: str | None = None

    def init_script(self, config: Config) -> str:
        return no_submit_script(self.release_name)

    @property
    def sealed(self) -> bool:
        return self._sealed or (self._locked and self._permit is None)

    def lock(self) -> None:
        """Refuse everything. Only one permitted submission can ever pass after this."""
        self._locked = True

    def arm(self, permit: Permit) -> None:
        if self._sealed or not self._locked or self._permit is not None:
            raise Blocked("submission_permit_refused")
        if self.frozen is None and not self.compat:
            raise Blocked("page_scripts_not_frozen")
        self._permit = permit

    def handle(self, route: Route) -> None:
        if self._sealed or not self._locked:
            super().handle(route)  # browsing before anything is typed: GET and HEAD only
            return
        request = route.request
        permit = self._permit
        if permit and self.transmissions and request.method == "POST" and request.url == permit.url:
            self.duplicates_blocked += 1
        elif permit and not self.transmissions and permit.matches(request):
            self._transmit(route, request, permit)
            return
        else:
            description = f"{request.method} {urlsplit(request.url).path}"
            self.blocked_after_seal.append(description)
            if permit and request.method not in ("GET", "HEAD"):
                self.refused_submissions.append(description)
        route.abort("blockedbyclient")

    def _transmit(self, route: Route, request: Request, permit: Permit) -> None:
        headers = self._outgoing_headers(request, permit)
        body = encode_body(permit.fields, permit.submitter)
        self.transmissions = 1  # recorded BEFORE anything leaves; never reset
        try:
            response = self.fetch(
                permit.url, method="POST", headers=headers, data=body, max_retries=0,
                timeout=permit.timeout_ms,
            )
            self.response_status = response.status
            url = permit.url
            for _ in range(MAX_REDIRECTS):
                location = response.headers.get("location")
                # 307 and 308 would send the data a second time, so are not followed.
                if response.status not in (301, 302, 303) or not location:
                    break
                try:
                    url = redirect_target(url, location, self.origin_for(url) or self.origin)
                except BadRedirect as refused:
                    self.response_error = refused.reason
                    route.abort("blockedbyclient")
                    return
                response = self.fetch(url, method="GET", timeout=permit.timeout_ms)
            if 300 <= response.status < 400:
                self.response_error = "redirect_not_followed"
                route.abort("blockedbyclient")
                return
            self.final_status = response.status
            route.fulfill(response=response)
        except PlaywrightError:
            self.response_error = "no_response"
            route.abort("failed")

    def _outgoing_headers(self, request: Request, permit: Permit) -> dict[str, str]:
        """Built here from known values. Nothing is copied from the page's request."""
        headers = {
            "content-type": URLENCODED,
            "accept": ACCEPT,
            "origin": permit.origin,
        }
        if self.user_agent:
            headers["user-agent"] = self.user_agent
        if "referer" in request.headers:  # already checked against the permitted values
            headers["referer"] = request.headers["referer"]
        if permit.scripted:  # recognised, and already checked by Permit.matches
            headers.update({n: request.headers[n] for n in SCRIPT_HEADERS if n in request.headers})
        return headers


def lock_network(session: Session) -> None:
    """Lock before typing, and verify it. Raise Blocked if unsure."""
    guard = session.guard
    if not isinstance(guard, SubmissionGuard):
        raise Blocked("not_in_submission_mode")
    try:
        guard.lock()
        seen = len(guard.blocked_after_seal)
        refused = session._request_is_refused() and len(guard.blocked_after_seal) > seen
    except PlaywrightError:
        raise Blocked("isolation_not_established") from None
    if not refused:
        raise Blocked("isolation_not_established")
    session.isolated = True


@dataclass
class Prepared:
    permit: Permit
    button: Locator


def record_form(session: Session, form: InquiryForm, plan: FillPlan) -> dict:
    """The form as it is BEFORE typing: what the permit is later checked against."""
    return snapshot_form(session.context, session.page, plan.steps[0].ref, form.frame)


def prepare_submission(
    session: Session, form: InquiryForm, plan: FillPlan, baseline: dict,
    facts: VehicleFacts = NOTHING_KNOWN,
) -> Prepared:
    """Check everything about the filled form (in strict mode after freezing the page).

    Raise rather than submit if in doubt.
    """
    guard = session.guard
    if not isinstance(guard, SubmissionGuard):
        raise Blocked("not_in_submission_mode")
    if plan.consent_required or plan.problems:
        raise Blocked("form_not_eligible_for_submission")
    ref = plan.steps[0].ref
    compat = session.config.compatibility
    if not compat:
        # From here the page cannot change anything between the checks and the click.
        guard.frozen = freeze_scripts(session.context, session.page)
        session.pause(200)  # anything already on its way arrives now, and is refused
        if run_isolated(session.context, session.page, ref, INLINE_HANDLER_RUNS):
            raise Blocked("page_scripts_not_frozen")
    found = run_isolated(session.context, session.page, ref, INSPECT_SCRIPT, frame=form.frame)

    if found is None:
        raise Blocked("unsupported_form")
    if found["method"] != "post":
        raise Blocked("unsupported_method")
    if found["enctype"] not in ("", URLENCODED) or found["files"]:
        raise Blocked("unsupported_encoding")
    if found["target"] not in ("", "_self"):
        raise Blocked("unsupported_form_target")
    target = guard.origin_for(found["action"])
    if target is None:
        raise Blocked("form_sends_to_other_origin")
    if target != guard.origin:  # a form provider needs its own permission
        authorize_submission(target, session.config)
    if found["action"] != baseline["action"]:
        raise Blocked("destination_changed_by_page")  # the address itself can carry data
    if len(found["buttons"]) != 1:
        raise Blocked("no_single_submit_button")
    button = found["buttons"][0]
    if button["overrides"]:
        raise Blocked("button_overrides_form_action")
    if button["type"] != "submit":
        raise Blocked("unsupported_submit_button")
    submit_button = form.frame.locator('[data-autolead-submit="0"]')
    if not compat:
        handlers = _handlers_on(session, form, submit_button)
        if handlers:
            session.trace.event("script_handled_form", level="warning", handlers=handlers[:5])
            raise Blocked("script_handled_form")
    for step in plan.steps:
        if step.action in ("fill", "select") and found["values"].get(step.ref) != step.value:
            raise Invalid("value_changed_by_page")
    if found["ticked"]:
        raise Blocked("checkbox_ticked_by_page")  # never consent or opt in for a person
    if found["invalid"]:
        raise Invalid("form_has_invalid_fields")

    def refused(reason: str, name: str) -> None:
        session.trace.event("form_field_refused", level="warning", reason=reason, field=name[:60])

    fields = authorized_fields(
        baseline, plan, found["data"], session.config.contact,
        session.config.permitted_hidden_fields, refused, facts, compat)
    submitter = authorized_submitter(
        button, baseline, session.config.contact, session.config.permitted_submit_buttons)
    if submitter and submitter[0] in dict(fields):
        raise Blocked("duplicate_form_field")

    # The Origin and Referer a browser writes come from the frame the form is in.
    origin = parse_origin(urldefrag(form.frame.url).url)
    permit = Permit(
        url=found["action"],
        frame=form.frame,
        fields=fields,
        submitter=submitter,
        timeout_ms=session.config.submit_timeout_s * 1000,
        origin=origin.header,
        # A browser's default Referer is the page's own address, or just the site's.
        referers=(urldefrag(form.frame.url).url, f"{origin.header}/"),
        scripted=compat,
    )
    if compat:
        _release_blocker(session, form)  # the tool's own safeguard: the guard now decides
    return Prepared(permit, submit_button)


def _release_blocker(session: Session, form: InquiryForm) -> None:
    """Let the page's own submit run again (in strict mode this happens in _handlers_on)."""
    try:
        form.frame.evaluate("name => window[name] && window[name]()", session.guard.release_name)
    except PlaywrightError:
        raise Blocked("form_disappeared") from None


def _handlers_on(session: Session, form: InquiryForm, button: Locator) -> list[str]:
    """The page's scripts that would take part in submitting this form."""
    marker = f"data-autolead-target-{secrets.token_hex(8)}"
    try:
        # Take away the tool's own submit blocker, so only the page's scripts remain.
        form.frame.evaluate("name => window[name] && window[name]()", session.guard.release_name)
        button.evaluate("(b, name) => b.setAttribute(name, '')", marker, timeout=3000)
    except PlaywrightError:
        raise Blocked("form_disappeared") from None
    return script_handlers(session.guard.frozen, marker)


def submit_once(session: Session, prepared: Prepared) -> None:
    """Click the submit button exactly once. Never retries."""
    guard = session.guard
    if not isinstance(guard, SubmissionGuard) or guard.clicks:
        raise Blocked("submission_already_attempted")
    guard.arm(prepared.permit)
    guard.clicks = 1
    try:
        prepared.button.click(timeout=(session.config.submit_timeout_s + 5) * 1000)
    except PlaywrightError:
        pass  # whether anything was sent is judged from the guard's records
