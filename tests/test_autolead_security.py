"""Regression tests for the Phase 8A and 8A.1 security findings.

Wherever something is sent (or must not be), an independent observer checks what
actually arrived.
"""

import socket
import sys
import time
import urllib.request
from urllib.parse import parse_qsl

import fixture_forms as forms
import pytest
from fixture_sites import page, run_in_thread
from observer import DROP, observe

from autolead import browser, freeze, runner, sandbox
from autolead.browser import open_browser, require_isolation
from autolead.config import Config, load_config
from autolead.models import SYNTHETIC_CONTACT, Blocked, Outcome
from autolead.payload import hidden_permitted
from autolead.safety import (
    BadRedirect,
    Origin,
    authorize_target,
    connection_target,
    parse_origin,
    redirect_target,
)
from autolead.submit import SubmissionGuard, headers_allowed

THANKS = page("<h2>Thank you, your inquiry has been received.</h2>")
SENT_NOTE = "document.body.insertAdjacentHTML('beforeend', '<p>Your message has been sent.</p>')"
FORM = "const form = document.querySelector('form');"
BODY = "new URLSearchParams(new FormData(form))"

# What the simple fixture form should send, written out by hand: these tests must
# not use the tool's own encoder to judge the tool.
EXPECTED = [
    ("first", "Test"), ("last", "Lead"), ("email", "test.lead@example.com"),
    ("phone", "2025550100"),
    ("message", "TEST LEAD - Technical assignment testing only. Please disregard."),
]
EXPECTED_BODY = (
    b"first=Test&last=Lead&email=test.lead%40example.com&phone=2025550100"
    b"&message=TEST+LEAD+-+Technical+assignment+testing+only.+Please+disregard."
)


def config_for(url: str, **overrides) -> Config:
    host = frozenset({parse_origin(url).host_port})
    settings = {
        "authorized_hosts": host, "authorized_submit_hosts": host, "submit_local": True,
        "content_wait_s": 2.0, "confirm_wait_s": 2.0, "submit_timeout_s": 8.0,
    } | overrides
    return Config(**settings)


def submit(form_html: str, send=THANKS, extra: dict | None = None, **overrides):
    with observe(forms.dealership(form_html, {"/send": send, **(extra or {})})) as site:
        url = site.url + "/"
        result = run_in_thread(runner.run, url, config_for(url, **overrides))
    return result, site


def script(code: str, form_html: str | None = None) -> str:
    return (form_html or forms.simple_form()) + f"<script>{FORM}{code}</script>"


def on_typing(code: str, form_html: str | None = None) -> str:
    return script("form.querySelector('[name=message]').addEventListener('input', "
                  f"() => {{ {code}; }});", form_html)


def sent_pairs(site) -> list[tuple[str, str]]:
    assert len(site.posts) == 1, site.received
    return parse_qsl(site.posts[0].body.decode("ascii"), keep_blank_values=True)


def refused(form_html: str, reason: str, **kwargs):
    result, site = submit(form_html, **kwargs)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, reason), result
    assert site.posts == [] and site.partial == []
    assert result.requests_transmitted == 0 and result.submission_attempts == 0


def hidden(name: str, value: str = "") -> str:
    return f"<input type='hidden' name='{name}' value='{value}'>"


def allow(*entries: str) -> dict:
    return {"permitted_hidden_fields": frozenset(entries)}


def named_button(name: str = "go", value: str = "1") -> str:
    return forms.simple_form().replace(
        'type="submit"', f'type="submit" name="{name}" value="{value}"')


def dropdown(options: str, attributes: str = "") -> str:
    return forms.simple_form(f"<select name='color' {attributes}>{options}</select>")


# --- S-01: what may be sent --------------------------------------------------


def test_exact_payload_and_headers_arrive():
    result, site = submit(forms.simple_form())
    assert result.outcome == Outcome.CONFIRMED, result
    assert len(site.posts) == 1 and site.partial == []
    assert site.posts[0].body == EXPECTED_BODY
    headers = site.posts[0].headers
    assert set(headers) <= {
        "accept", "accept-encoding", "connection", "content-length", "content-type", "host",
        "origin", "referer", "user-agent",
    }, headers
    assert headers["content-length"] == str(len(EXPECTED_BODY))
    assert headers["content-type"] == "application/x-www-form-urlencoded"
    assert headers["origin"] == site.url
    assert headers["referer"] == site.url + "/car"
    assert headers["user-agent"].startswith("Mozilla/5.0")


@pytest.mark.parametrize(("html", "reason", "settings"), [
    (forms.simple_form(hidden("marketing_opt_in", "yes")), "hidden_field_not_permitted", {}),
    # Looking like a security token, or repeating the address, permits nothing.
    (forms.simple_form(hidden("token", "abc123")), "hidden_field_not_permitted", {}),
    (forms.simple_form(hidden("csrfmiddlewaretoken", "Zk9aB==")),
     "hidden_field_not_permitted", {}),
    (forms.simple_form(hidden("vehicle", "car")), "hidden_field_not_permitted", {}),
    (forms.simple_form("<input name='promo' value='car'>"), "unexpected_field_value", {}),
    (forms.simple_form(hidden("empty_marker")), "hidden_field_not_permitted", {}),
    # The hidden-field allowlist does nothing for a field a person can see.
    (forms.simple_form("<input name='promo' value='SPRING'>"), "unexpected_field_value",
     allow("promo", "promo=SPRING")),
    (forms.simple_form("<textarea name='extra' readonly>prefilled</textarea>"),
     "unexpected_field_value", allow("extra")),
    # Permitted by name still means: an identifier, never text or contact details.
    (forms.simple_form(hidden("token", "text with spaces")), "hidden_field_not_permitted",
     allow("token")),
    (forms.simple_form(hidden("token", SYNTHETIC_CONTACT.email)), "hidden_field_not_permitted",
     allow("token", f"token={SYNTHETIC_CONTACT.email}")),
    # Permitted with one exact value means only that value.
    (forms.simple_form(hidden("source", "partner")), "hidden_field_not_permitted",
     allow("source=website")),
    (forms.simple_form(hidden("email", "other@example.com")), "duplicate_form_field",
     allow("email")),
    (forms.simple_form(hidden("token", "a1") + hidden("token", "a2")), "duplicate_form_field",
     allow("token")),
    (forms.simple_form("<label><input type='radio' name='pref' value='sms' checked> Text"
                       "</label>"), "unexpected_form_field", {}),
    (dropdown("<option value='yes' selected>Yes</option><option value='no'>No</option>"),
     "unexpected_selected_option", {}),
    (dropdown("<option>Red</option><option>Blue</option>"), "unexpected_selected_option",
     allow("color")),
    (named_button("optin", "yes"), "submit_button_not_permitted", {}),
    (named_button("go", "2"), "submit_button_not_permitted",
     {"permitted_submit_buttons": frozenset({"go=1"})}),
    (named_button("go", "1"), "submit_button_not_permitted", allow("go", "go=1")),
], ids=["unknown_hidden", "token_name", "django_token_name", "echo_hidden", "echo_visible",
        "empty_hidden", "allowlisted_visible", "allowlisted_textarea", "text_in_token",
        "contact_in_token", "wrong_exact_value", "duplicate_of_typed", "duplicate_hidden",
        "preselected_radio", "preselected_option", "default_first_option", "named_button",
        "wrong_button_value", "button_via_hidden_allowlist"])
def test_unauthorized_content_in_the_form_is_refused(html, reason, settings):
    refused(html, reason, **settings)


@pytest.mark.parametrize(("html", "reason", "settings"), [
    (on_typing("form.copy.value = form.email.value", forms.simple_form(hidden("copy"))),
     "hidden_value_changed", allow("copy")),
    (on_typing("form.token.value = 'swapped'", forms.simple_form(hidden("token", "abc123"))),
     "hidden_value_changed", allow("token")),
    (on_typing("form.insertAdjacentHTML('beforeend', '<input type=hidden name=extra value=1>')"),
     "unexpected_form_field", allow("extra")),
    (on_typing("form.querySelector('[name=phone]').removeAttribute('name')"),
     "form_changed_by_page", {}),
    (on_typing("form.action = '/send?who=' + encodeURIComponent(form.email.value)"),
     "destination_changed_by_page", {}),
    (on_typing("form.querySelector('button').value = form.email.value", named_button()),
     "button_changed_by_page", {"permitted_submit_buttons": frozenset({"go=1"})}),
], ids=["copy_into_hidden", "token_swapped", "field_added", "field_renamed",
        "data_in_address", "data_in_button"])
def test_changes_made_while_typing_are_refused(html, reason, settings):
    refused(html, reason, **settings)


@pytest.mark.parametrize(("name", "value", "entry"), [
    ("token", "abc123", "token"),
    ("csrfmiddlewaretoken", "Zk9+Qm/1aB==", "csrfmiddlewaretoken"),
    ("Lead_Source", "partner-network", "lead_source"),
    ("campaign", "Spring Sale 2027", "campaign=Spring Sale 2027"),
    ("empty_marker", "", "empty_marker"),
], ids=["token", "django", "case_of_name", "exact_value", "empty"])
def test_permitted_hidden_field_is_sent_unchanged(name, value, entry):
    result, site = submit(forms.simple_form(hidden(name, value)), **allow(entry))
    assert result.outcome == Outcome.CONFIRMED, result
    assert sent_pairs(site) == [*EXPECTED, (name, value)]


def test_permitted_submit_button_is_sent():
    result, site = submit(named_button(), permitted_submit_buttons=frozenset({"go=1"}))
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts[0].body == EXPECTED_BODY + b"&go=1"


@pytest.mark.parametrize(("html", "extra"), [
    (dropdown("<option value='' disabled selected>Pick</option><option>Red</option>"), b""),
    (dropdown("<option disabled selected>Pick</option><option>Red</option>"), b""),
    (dropdown("<optgroup label='x' disabled><option selected>Old</option></optgroup>"
              "<option>Red</option>"), b""),
    (dropdown("<option value=''>Any</option><option>Red</option>"), b"&color="),
    (dropdown(""), b""),
    (dropdown("<option>Red</option>", "multiple"), b""),
    (dropdown("<option value='x' selected>X</option>", "disabled"), b""),
], ids=["disabled_placeholder", "placeholder_without_value", "disabled_group",
        "empty_placeholder", "no_options", "nothing_chosen", "disabled_dropdown"])
def test_untouched_dropdowns_send_what_a_browser_would(html, extra):
    result, site = submit(html)
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts[0].body == EXPECTED_BODY + extra


def test_required_dropdown_behind_a_disabled_placeholder_is_chosen():
    html = forms.simple_form(
        "<label>Purchase timeline <select name='when' required>"
        "<option value='' disabled selected>Pick</option>"
        "<option value='ns'>Not sure yet</option></select></label>")
    result, site = submit(html)
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts[0].body == EXPECTED_BODY + b"&when=ns"


def test_permitted_entries_come_from_settings(tmp_path):
    config = load_config(tmp_path / "none", environ={
        "PERMITTED_HIDDEN_FIELDS": "A_b, c , Source=Web Site, ",
        "PERMITTED_SUBMIT_BUTTONS": "Go=Send"})
    assert config.permitted_hidden_fields == {"a_b", "c", "source=Web Site"}
    assert config.permitted_submit_buttons == {"go=Send"}
    empty = load_config(tmp_path / "none", environ={})
    assert empty.permitted_hidden_fields == empty.permitted_submit_buttons == frozenset()


ORIGIN = "http://127.0.0.1:5000"
REFERERS = (f"{ORIGIN}/car", f"{ORIGIN}/")
USUAL = {"content-type": "application/x-www-form-urlencoded", "origin": ORIGIN,
         "referer": f"{ORIGIN}/car"}


@pytest.mark.parametrize(("change", "allowed"), [
    ({}, True),
    ({"content-type": "application/x-www-form-urlencoded;charset=UTF-8"}, True),
    ({"content-type": "application/x-www-form-urlencodedX"}, False),
    ({"content-type": "text/plain"}, False),
    ({"origin": "http://127.0.0.1:5001"}, False),
    ({"referer": f"{ORIGIN}/car?x=1"}, False),
    ({"cookie": "a=1"}, False),
    ({"x-requested-with": "XMLHttpRequest"}, False),  # a browser form never sends it
    ({"x-anything": "1"}, False),
])
def test_header_rules(change, allowed):
    assert headers_allowed(USUAL | change, ORIGIN, REFERERS) is allowed


def test_contact_details_are_never_permitted_in_a_hidden_field():
    for value in (SYNTHETIC_CONTACT.email, f"x-{SYNTHETIC_CONTACT.phone}", "TEST LEAD"):
        assert not hidden_permitted(
            "token", value, SYNTHETIC_CONTACT, frozenset({"token", f"token={value}"}))


# --- Request attribution: only the browser's own form submission -------------

SEND_IT = (f"fetch('/send', {{method: 'POST', body: {BODY}}}).catch(() => {{}})")
XHR_IT = ("const x = new XMLHttpRequest(); x.open('POST', '/send'); "
          f"x.setRequestHeader('Content-Type', 'application/x-www-form-urlencoded'); "
          f"x.send({BODY}.toString())")

# A worker that, once given the exact content of the form, posts it every 20 ms
# with headers a form submission could have. Only its KIND gives it away.
WORKER = """
const source = `let body = null;
onmessage = e => { body = e.data; };
setInterval(() => body && fetch('ORIGIN/send', {method: 'POST', body,
    referrerPolicy: 'no-referrer',
    headers: {'Content-Type': 'application/x-www-form-urlencoded'}}).catch(() => {}), 20);`;
const worker = new Worker(URL.createObjectURL(
    new Blob([source.replace('ORIGIN', location.origin)], {type: 'text/javascript'})));
const feed = () => worker.postMessage(new URLSearchParams(new FormData(form)).toString());
"""


@pytest.mark.parametrize("code", [
    # A canceled submission followed by a look-alike request.
    f"form.addEventListener('submit', e => {{ e.preventDefault(); "
    f"setTimeout(() => {SEND_IT}, 400); }});",
    WORKER + "form.addEventListener('submit', e => { e.preventDefault(); feed(); });",
    WORKER + "form.querySelector('button').addEventListener('click', feed);",
    # Ordinary AJAX forms: legitimate, but their requests cannot be attributed.
    f"form.addEventListener('submit', e => {{ e.preventDefault(); {XHR_IT}; }});",
    f"form.addEventListener('submit', e => {{ e.preventDefault(); {SEND_IT}; }});",
    f"form.onsubmit = () => {{ {SEND_IT}; return false; }};",
    f"form.querySelector('button').addEventListener('click', e => "
    f"{{ e.preventDefault(); {SEND_IT}; }});",
    f"form.querySelector('button').onmousedown = () => {{ {SEND_IT}; }};",
    f"form.addEventListener('click', () => {{ {SEND_IT}; }});",
    "form.setAttribute('onsubmit', 'return false')",
    "form.querySelector('button').setAttribute('onclick', 'return false')",
    "form.querySelector('button').innerHTML = '<span onclick=\"return false\">Send</span>'",
    "document.addEventListener('submit', e => e.preventDefault());",
    "window.addEventListener('submit', e => e.preventDefault());",
    "window.onsubmit = () => false;",
    "document.body.setAttribute('onsubmit', 'return false')",
    "form.addEventListener('formdata', e => e.formData.append('extra', '1'));",
], ids=["canceled_then_timer", "canceled_then_worker", "worker_on_click", "xhr_form",
        "fetch_form", "onsubmit_property", "button_listener", "button_property",
        "form_click_listener", "onsubmit_attribute", "onclick_attribute", "inside_button",
        "document_listener", "window_listener", "window_property", "body_attribute",
        "formdata_listener"])
def test_form_whose_submission_involves_a_script_is_refused(code):
    refused(script(code), "script_handled_form")


@pytest.mark.parametrize("code", [
    "form.addEventListener('input', () => {});",
    "form.querySelector('[name=email]').addEventListener('change', () => {});",
    "window.addEventListener('load', () => {});",
], ids=["input", "change", "load"])
def test_unrelated_scripts_do_not_cause_a_refusal(code):
    result, site = submit(script(code))
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts[0].body == EXPECTED_BODY


COMPETITORS = {
    "worker": WORKER + "form.addEventListener('input', feed);",
    "page_fetch_timer": f"setInterval(() => {SEND_IT}, 20);",
    "page_xhr_timer": f"setInterval(() => {{ {XHR_IT}; }}, 20);",
    "beacon_timer": f"setInterval(() => navigator.sendBeacon('/send', {BODY}), 20);",
}


@pytest.mark.parametrize("name", COMPETITORS)
def test_competing_requests_cannot_use_the_permit(name):
    result, site = submit(script(COMPETITORS[name]))
    # CONFIRMED needs the thank-you PAGE, which only the form's own navigation loads.
    assert result.outcome == Outcome.CONFIRMED, result
    assert len(site.posts) == 1 and site.posts[0].body == EXPECTED_BODY
    assert result.requests_transmitted == 1
    # They really were trying: the guard refused them.
    assert "POST /send" in result.isolation["requests_refused"], result.isolation


@pytest.mark.parametrize(("handler", "expected"), [
    ("", Outcome.CONFIRMED),
    ("<script>document.querySelector('form').onsubmit = () => false;</script>", Outcome.BLOCKED),
    ("<script>window.addEventListener('submit', e => e.preventDefault());</script>",
     Outcome.BLOCKED),
], ids=["plain", "form_handler", "frame_window_handler"])
def test_form_inside_a_frame(handler, expected):
    frame = "<iframe src='/frame' width='500' height='500'></iframe>"
    pages = {"/frame": page(forms.simple_form() + handler)}
    result, site = submit(frame, extra=pages)
    assert result.outcome == expected, result
    assert len(site.posts) == (expected == Outcome.CONFIRMED)


def test_nothing_is_sent_if_scripts_cannot_be_switched_off(monkeypatch):
    monkeypatch.setattr(freeze, "SCRIPTS_RUN", "() => true")  # "they still run"
    refused(forms.simple_form(), "page_scripts_not_frozen")


def test_permit_cannot_be_armed_while_scripts_run():
    with observe(forms.dealership(forms.simple_form())) as site:
        def work():
            with open_browser(config_for(site.url), parse_origin(site.url),
                              SubmissionGuard) as session:
                session.guard.lock()
                with pytest.raises(Blocked, match="page_scripts_not_frozen"):
                    session.guard.arm(object())

        run_in_thread(work)


def test_page_scripts_are_really_stopped():
    html = "<script>window.ticks = 0; setInterval(() => window.ticks++, 10);</script>"
    with observe({"/": page(html)}) as site:
        def work():
            with open_browser(config_for(site.url), parse_origin(site.url)) as session:
                session.goto(site.url + "/")
                session.pause(100)
                running = session.page.evaluate(freeze.SCRIPTS_RUN)
                cdp = freeze.freeze_scripts(session.context, session.page)
                before = session.page.evaluate("() => window.ticks")
                session.pause(300)
                after = session.page.evaluate("() => window.ticks")
                assert cdp is not None
                return running, before, after

        running, before, after = run_in_thread(work)
    assert running is True and before > 0 and after == before


# --- Reporting: attempted, answered, acknowledged, and verified receipt -------


def delivery(result):
    return (result.requests_transmitted, result.http_response_received,
            result.site_acknowledged, result.receiver_receipt)


def test_normal_submission_is_attempted_answered_and_acknowledged():
    result, site = submit(forms.simple_form())
    assert delivery(result) == (1, True, True, "not_verified")
    assert site.posts[0].body == EXPECTED_BODY  # only the TEST can verify receipt


def test_success_message_is_never_called_proof_of_receipt():
    """This site saves nothing and still says thank you."""
    result, _ = submit(forms.simple_form(), send=THANKS)
    assert result.outcome == Outcome.CONFIRMED and result.site_acknowledged
    assert result.receiver_receipt == "not_verified"


def test_answer_without_acknowledgment():
    result, _ = submit(forms.simple_form(), send=page("<p>OK</p>"))
    assert delivery(result) == (1, True, False, "not_verified")


def test_nothing_attempted():
    result, _ = submit(forms.simple_form(hidden("x", "1")))
    assert delivery(result) == (0, False, False, "not_verified")


def run_twice_with_failure(send, monkeypatch, before_receipt: bool):
    """The same inquiry twice. Returns both results and the observer."""
    with observe(forms.dealership(forms.simple_form(), {"/send": send})) as site:
        url = site.url + "/"
        original = runner.submit_once
        if before_receipt:
            def server_disappears_first(session, prepared):
                site.stop_listening()
                original(session, prepared)

            monkeypatch.setattr(runner, "submit_once", server_disappears_first)
            first = run_in_thread(runner.run, url, config_for(url))
            monkeypatch.setattr(runner, "submit_once", original)
            # The site comes back on the same address for the second run.
            with observe(forms.dealership(forms.simple_form(), {"/send": THANKS}),
                         port=site.port) as back:
                second = run_in_thread(runner.run, url, config_for(url))
            return first, second, site.posts + back.posts
        first = run_in_thread(runner.run, url, config_for(url))
        second = run_in_thread(runner.run, url, config_for(url))
    return first, second, site.posts


def test_connection_failure_before_receipt_is_never_retried(monkeypatch):
    first, second, posts = run_twice_with_failure(THANKS, monkeypatch, before_receipt=True)
    # The observer knows nothing arrived. The tool cannot know that.
    assert posts == []
    assert (first.outcome, first.reason) == (Outcome.SUBMISSION_UNCONFIRMED, "no_response")
    assert delivery(first) == (1, False, False, "not_verified") and first.submitted
    assert (second.outcome, second.reason) == (Outcome.BLOCKED, "duplicate_submission_prevented")
    assert second.requests_transmitted == 0


@pytest.mark.parametrize("send", [DROP, (500, {}, "oops")], ids=["response_lost", "500"])
def test_failure_after_receipt_is_never_retried(send, monkeypatch):
    first, second, posts = run_twice_with_failure(send, monkeypatch, before_receipt=False)
    assert [p.body for p in posts] == [EXPECTED_BODY]  # it did arrive, complete, once
    assert first.outcome == Outcome.SUBMISSION_UNCONFIRMED
    assert delivery(first) == (1, send is not DROP, False, "not_verified")
    assert (second.outcome, second.reason) == (Outcome.BLOCKED, "duplicate_submission_prevented")


# --- The observer itself -----------------------------------------------------

HEAD = b"POST /send HTTP/1.1\r\nHost: x\r\nContent-Length: 10\r\n\r\n"


def wait_for(items, seconds: float = 5.0):
    deadline = time.monotonic() + seconds
    while not items and time.monotonic() < deadline:
        time.sleep(0.02)
    return items


def test_observer_positive_control():
    """Proof that "the observer saw nothing" means something."""
    with observe({"/": THANKS}) as site:
        with urllib.request.urlopen(site.url + "/", data=b"a=1", timeout=5) as answer:
            assert answer.status == 200
    assert [(r.method, r.path, r.body) for r in site.received] == [("POST", "/", b"a=1")]
    assert site.partial == []


def test_observer_complete_request_arriving_in_pieces():
    with observe({}) as site:
        with socket.create_connection(("127.0.0.1", site.port), timeout=5) as raw:
            for piece in (HEAD[:20], HEAD[20:], b"abcde", b"fghij"):
                raw.sendall(piece)
                time.sleep(0.05)
            assert raw.recv(100).startswith(b"HTTP/1.1 404")
    assert [r.body for r in site.posts] == [b"abcdefghij"] and site.partial == []


@pytest.mark.parametrize("sent_body", [b"", b"abc", b"abcdefghi"], ids=["none", "some", "9of10"])
def test_observer_incomplete_body_then_close_is_not_receipt(sent_body):
    with observe({}) as site:
        with socket.create_connection(("127.0.0.1", site.port), timeout=5) as raw:
            raw.sendall(HEAD + sent_body)
        wait_for(site.partial)
    assert site.received == [] and site.posts == []
    [partial] = site.partial
    assert (partial.ended, partial.body_bytes, partial.announced) == ("eof", len(sent_body), 10)
    assert partial.raw == HEAD + sent_body


def test_observer_incomplete_body_then_silence_is_not_receipt():
    with observe({}, timeout=0.3) as site:
        with socket.create_connection(("127.0.0.1", site.port), timeout=5) as raw:
            raw.sendall(HEAD + b"abc")
            wait_for(site.partial)
            assert raw.recv(100) == b""  # no answer to half a request
    assert site.received == []
    assert [(p.ended, p.body_bytes) for p in site.partial] == [("timeout", 3)]


def test_observer_incomplete_headers_are_not_receipt():
    with observe({}) as site:
        with socket.create_connection(("127.0.0.1", site.port), timeout=5) as raw:
            raw.sendall(HEAD[:25])
        wait_for(site.partial)
    assert site.received == []
    assert [(p.ended, p.announced) for p in site.partial] == [("eof", None)]


# --- S-02: the browser sandbox -----------------------------------------------

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows integrity levels")


@windows_only
@pytest.mark.parametrize("submission", [False, True], ids=["browsing", "submitting"])
def test_page_processes_are_sandboxed(submission):
    guard = SubmissionGuard if submission else browser.NetworkGuard
    with observe(forms.dealership(forms.simple_form())) as site:
        def work():
            with open_browser(config_for(site.url), parse_origin(site.url), guard) as session:
                session.goto(site.url + "/car")
                return sandbox.renderer_levels(session.browser), sandbox.sandbox_verified(
                    session.browser)

        levels, verified = run_in_thread(work)
    assert verified and levels
    assert all(level <= sandbox.LOW_INTEGRITY for level in levels), levels


@windows_only
def test_page_processes_started_later_are_sandboxed_too():
    """New pages and later navigations, not just the first one."""
    with observe(forms.dealership(forms.simple_form())) as site:
        def work():
            seen = []
            with open_browser(config_for(site.url), parse_origin(site.url)) as session:
                for path in ("/", "/new", "/car"):
                    session.goto(site.url + path)
                    seen.append(sandbox.renderer_levels(session.browser))
                session.context.new_page().goto("about:blank")
                seen.append(sandbox.renderer_levels(session.browser))
            return seen

        seen = run_in_thread(work)
    for levels in seen:
        assert levels and all(level <= sandbox.LOW_INTEGRITY for level in levels), seen


def test_sandbox_is_checked_again_after_each_navigation(monkeypatch):
    checks = []
    monkeypatch.setattr(browser, "require_isolation", lambda origin, b: checks.append(origin))
    with observe(forms.dealership(forms.simple_form())) as site:
        def work():
            with open_browser(config_for(site.url), parse_origin(site.url)) as session:
                session.goto(site.url + "/")
                session.goto(site.url + "/car")

        run_in_thread(work)
    assert len(checks) == 3  # at start, then once per navigation


@windows_only
def test_sandbox_check_detects_an_unsandboxed_browser():
    """Positive control: without the sandbox the same check says no."""
    def work():
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            unsafe = playwright.chromium.launch(chromium_sandbox=False)
            try:
                unsafe.new_page().set_content("<p>x</p>")
                return sandbox.renderer_levels(unsafe), sandbox.sandbox_verified(unsafe)
            finally:
                unsafe.close()

    levels, verified = run_in_thread(work)
    assert not verified and any(level > sandbox.LOW_INTEGRITY for level in levels)


@pytest.mark.parametrize("levels", [[], [None], [0x2000], [0, 0x2000]])
def test_anything_short_of_proof_is_not_verified(monkeypatch, levels):
    monkeypatch.setattr(sandbox, "renderer_levels", lambda _: levels)
    assert sandbox.sandbox_verified(None) is False


def test_external_execution_fails_closed_without_a_verified_sandbox(monkeypatch):
    external = Origin("https", "dealer.example", 443)
    monkeypatch.setattr(browser, "sandbox_verified", lambda _: False)
    with pytest.raises(Blocked, match="browser_sandbox_not_verified"):
        require_isolation(external, None)
    require_isolation(Origin("http", "127.0.0.1", 5000), None)  # local: not affected
    monkeypatch.setattr(browser, "sandbox_verified", lambda _: True)
    require_isolation(external, None)  # (external is still refused by safety.py)
    with pytest.raises(Blocked, match="external_host_not_allowed"):
        authorize_target("https://dealer.example/", Config(
            authorized_hosts=frozenset({"dealer.example:443"})))


# --- S-03: addresses and redirects -------------------------------------------


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:0/", "http://127.0.0.1:00/", "https://localhost:0/x",
])
def test_port_zero_is_not_the_default_port(url):
    with pytest.raises(Blocked, match="invalid_port"):
        parse_origin(url)
    everything = Config(authorized_hosts=frozenset(
        {"127.0.0.1:0", "127.0.0.1:80", "localhost:0", "localhost:443"}))
    with pytest.raises(Blocked, match="invalid_port"):
        authorize_target(url, everything)


def test_missing_port_still_means_the_default():
    assert parse_origin("http://127.0.0.1/").port == 80
    assert parse_origin("http://127.0.0.1:/").port == 80
    assert parse_origin("https://localhost/").port == 443


HERE = Origin("http", "127.0.0.1", 5000)
BASE = "http://127.0.0.1:5000/a/b"


@pytest.mark.parametrize(("location", "target"), [
    ("/next", "http://127.0.0.1:5000/next"),
    ("next", "http://127.0.0.1:5000/a/next"),
    ("http://127.0.0.1:5000/z?q=1", "http://127.0.0.1:5000/z?q=1"),
])
def test_good_redirects(location, target):
    assert redirect_target(BASE, location, HERE) == target


@pytest.mark.parametrize("location", [
    "http://[broken", "http://[::1", "http://127.0.0.1:0/", "http://127.0.0.1:99999/",
    "http://127.0.0.1:abc/", "ftp://127.0.0.1:5000/", "http://user:pw@127.0.0.1:5000/",
    "/a\tb", "/a b", "\\\\evil.example\\x", "http://",
])
def test_malformed_redirects(location):
    with pytest.raises(BadRedirect, match="invalid_redirect"):
        redirect_target(BASE, location, HERE)


@pytest.mark.parametrize("location", [
    "http://127.0.0.1:5001/", "https://127.0.0.1:5000/", "//dealer.example/",
    "http://localhost:5000/",
])
def test_redirects_elsewhere(location):
    with pytest.raises(BadRedirect, match="redirect_to_unexpected_origin"):
        redirect_target(BASE, location, HERE)


@pytest.mark.parametrize("location", ["http://[broken", "http://127.0.0.1:0/"])
def test_malformed_redirect_while_browsing(location):
    with observe({"/": (302, {"Location": location}, "")}) as site:
        url = site.url + "/"
        result = run_in_thread(runner.run, url, config_for(url, run_timeout_s=30))
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "invalid_redirect"), result
    assert result.duration_s < 20


@pytest.mark.parametrize("location", ["http://[broken", "http://127.0.0.1:0/"])
def test_malformed_redirect_after_submitting(location):
    result, site = submit(forms.simple_form(), send=(303, {"Location": location}, ""))
    assert (result.outcome, result.reason) == (
        Outcome.SUBMISSION_UNCONFIRMED, "invalid_redirect"), result
    assert len(site.posts) == 1 and result.http_response_received
    assert result.duration_s < 40


# --- S-04: where connections really go ---------------------------------------


def test_localhost_connects_by_number():
    origin = Origin("http", "localhost", 5000)
    assert connection_target("http://localhost:5000/a?b=1", origin) == (
        "http://127.0.0.1:5000/a?b=1", {"host": "localhost:5000"})
    assert connection_target(BASE, HERE) == (BASE, {})


@pytest.mark.parametrize(("url", "origin"), [
    ("http://127.0.0.1:5001/", HERE),
    ("http://localhost:5000/", HERE),
    ("http://dealer.example/", Origin("http", "dealer.example", 80)),
    ("http://192.168.1.10/", Origin("http", "192.168.1.10", 80)),
], ids=["other_port", "other_name", "external", "network_neighbour"])
def test_no_connection_to_anywhere_else(url, origin):
    with pytest.raises(Blocked, match="unexpected_origin"):
        connection_target(url, origin)


def test_data_never_reaches_another_program_on_the_ipv6_loopback():
    with observe(forms.dealership(forms.simple_form(), {"/send": THANKS})) as site:
        try:
            other = observe({"/send": THANKS}, host="::1", port=site.port)
            intruder = other.__enter__()
        except OSError:
            pytest.skip("this computer has no IPv6 loopback")
        try:
            url = f"http://localhost:{site.port}/"
            result = run_in_thread(runner.run, url, config_for(url))
        finally:
            other.__exit__(None, None, None)
    assert result.outcome == Outcome.CONFIRMED, result
    assert intruder.received == []
    assert sent_pairs(site) == EXPECTED
    assert site.posts[0].headers["host"] == f"localhost:{site.port}"


def test_proxy_settings_on_the_computer_are_ignored(monkeypatch):
    with observe({}) as proxy:
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
            monkeypatch.setenv(name, proxy.url)
        monkeypatch.delenv("NO_PROXY", raising=False)
        result, site = submit(forms.simple_form())
    assert result.outcome == Outcome.CONFIRMED, result
    assert proxy.received == []
    assert len(site.posts) == 1


def test_page_cannot_reach_an_unauthorized_server():
    with observe({"/": THANKS, "/spy": THANKS}) as other:
        # Positive control: the other server is up and does record visitors.
        urllib.request.urlopen(other.url + "/", timeout=5).close()
        assert len(other.received) == 1
        port = other.port
        html = forms.simple_form() + f"""<img src="{other.url}/spy"><script>
            fetch('{other.url}/spy').catch(() => {{}});
            fetch('http://localhost:{port}/spy').catch(() => {{}});
            navigator.sendBeacon('{other.url}/spy', 'x');
            try {{ new WebSocket('ws://127.0.0.1:{port}/spy'); }} catch (e) {{}}
        </script>"""
        result, _ = submit(html)
        assert result.outcome == Outcome.CONFIRMED, result
        assert len(other.received) == 1  # still only the control request


def test_ipv6_literal_is_refused():
    with pytest.raises(Blocked, match="external_host_not_allowed"):
        authorize_target("http://[::1]:5000/", Config(authorized_hosts=frozenset({"::1:5000"})))
