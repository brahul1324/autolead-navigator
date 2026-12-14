"""Integration tests for controlled submission, using independent local fixtures.

Server-side request counts are checked in every case that matters.
"""

from urllib.parse import parse_qs, unquote_plus

import fixture_forms as forms
import pytest
from fixture_sites import delayed, page, redirect, run_in_thread, serve

from autolead import runner
from autolead.browser import NetworkGuard, Session, open_browser
from autolead.config import Config
from autolead.filling import fill_form, plan_fill
from autolead.forms import find_inquiry_form
from autolead.models import SYNTHETIC_CONTACT, Blocked, Outcome
from autolead.safety import parse_origin
from autolead.submit import (
    SubmissionGuard,
    lock_network,
    prepare_submission,
    record_form,
    submit_once,
)

THANKS = page("<h2>Thank you, your inquiry has been received.</h2>"
              "<p>Reference number: AB-12345</p>")


def config_for(url: str, **overrides) -> Config:
    host = frozenset({parse_origin(url).host_port})
    settings = {
        "authorized_hosts": host, "authorized_submit_hosts": host, "submit_local": True,
        "content_wait_s": 2.0, "confirm_wait_s": 2.0, "submit_timeout_s": 8.0,
    } | overrides
    return Config(**settings)


def submit_page(form_html: str, send=THANKS, extra: dict | None = None, **overrides):
    """Run the whole workflow against a fixture whose form posts to /send."""
    with serve(forms.dealership(form_html, {"/send": send, **(extra or {})})) as site:
        url = site.url + "/"
        result = run_in_thread(runner.run, url, config_for(url, **overrides))
    return result, site


def with_script(script: str, form_html: str | None = None) -> str:
    return (form_html or forms.simple_form()) + f"<script>{script}</script>"


FORM = "const form = document.querySelector('form');"


# --- Successful submissions on independent layouts ---------------------------


def test_plain_form():
    result, site = submit_page(forms.simple_form())
    assert (result.outcome, result.reason) == (Outcome.CONFIRMED, "new_success_message"), result
    assert site.posts == ["POST /send"]
    assert parse_qs(site.bodies[0]) == {
        "first": ["Test"], "last": ["Lead"], "email": [SYNTHETIC_CONTACT.email],
        "phone": [SYNTHETIC_CONTACT.phone], "message": [SYNTHETIC_CONTACT.message],
    }
    assert result.confirmation["reference"] == "AB-12345"


def test_redirect_after_post_with_hidden_token():
    html = forms.simple_form("<input type='hidden' name='token' value='abc123'>")
    result, site = submit_page(html, send=(303, {"Location": "/thanks"}, ""),
                               extra={"/thanks": THANKS},
                               permitted_hidden_fields=frozenset({"token"}))
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts == ["POST /send"] and "GET /thanks" in site.requests
    assert parse_qs(site.bodies[0])["token"] == ["abc123"]


def test_popup_layout():
    result, site = submit_page(forms.POPUP_LAYOUT)
    assert (result.outcome, result.form_location) == (Outcome.CONFIRMED, "modal"), result
    assert site.posts == ["POST /send"]


def test_script_built_layout_with_dropdowns():
    result, site = submit_page(forms.DYNAMIC_LAYOUT)
    assert result.outcome == Outcome.CONFIRMED, result
    sent = parse_qs(site.bodies[0])
    assert sent["contactPreference"] == ["e"] and sent["purchaseTimeline"] == ["ns"]


def test_marketing_box_and_spam_traps_are_not_sent():
    result, site = submit_page(forms.AUTOCOMPLETE_LAYOUT)
    assert result.outcome == Outcome.CONFIRMED, result
    sent = parse_qs(site.bodies[0], keep_blank_values=True)
    assert "p" not in sent  # pre-ticked marketing box was unticked
    assert sent["website"] == [""] and sent["fax"] == [""]


FETCH_FORM = with_script(FORM + """
    form.addEventListener('submit', async event => {
        event.preventDefault();
        await fetch('/send', {method: 'POST', body: new URLSearchParams(new FormData(form))});
        setTimeout(() => form.insertAdjacentHTML('afterend',
            '<p>Your message has been sent. Reference: ZX-99812</p>'), 800);
    });
""")


def test_javascript_submission_is_not_supported():
    """A script-made request cannot be attributed, so the form is refused unsent."""
    result, site = submit_page(FETCH_FORM, send=(200, {}, "{}"))
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "script_handled_form"), result
    assert site.posts == [] and result.submission_attempts == 0


def test_slow_server_answer():
    result, site = submit_page(forms.simple_form(), send=delayed(3, THANKS))
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts == ["POST /send"]


# --- Sent, but not confirmed. Never retried. ---------------------------------


@pytest.mark.parametrize(("send", "reason"), [
    (page("<p>OK</p>"), "no_confirmation_evidence"),
    ((200, {}, ""), "no_confirmation_evidence"),
    ((500, {}, "Thank you, your inquiry has been received."), "server_error"),
    ((502, {}, "Bad gateway"), "server_error"),
    ((404, {}, "Missing"), "http_404"),
    (page("<p>Your request will be sent once we review it.</p>"), "no_confirmation_evidence"),
    (page("<p>Your request has been received.</p><p role='alert'>Phone is invalid.</p>"),
     "conflicting_messages"),
], ids=["blank_ok", "empty", "500", "502", "404", "hedged", "conflicting"])
def test_unclear_answers_are_unconfirmed(send, reason):
    result, site = submit_page(forms.simple_form(), send=send)
    assert (result.outcome, result.reason) == (Outcome.SUBMISSION_UNCONFIRMED, reason), result
    assert site.posts == ["POST /send"]
    assert result.submitted is True


def test_changed_address_alone_is_not_success():
    result, site = submit_page(forms.simple_form(), send=(303, {"Location": "/next"}, ""),
                               extra={"/next": page("<h1>Our cars</h1>")})
    assert result.outcome == Outcome.SUBMISSION_UNCONFIRMED, result
    assert len(site.posts) == 1


def test_success_message_that_was_already_there_is_ignored():
    banner = "<p>Thank you, your inquiry has been received.</p>"
    result, site = submit_page(
        banner + forms.simple_form(), send=page(banner + "<h1>Welcome back</h1>"))
    assert (result.outcome, result.reason) == (
        Outcome.SUBMISSION_UNCONFIRMED, "only_stale_success_message"), result
    assert len(site.posts) == 1


def test_server_that_never_answers_in_time():
    result, site = submit_page(forms.simple_form(), send=delayed(5, THANKS), submit_timeout_s=1.5)
    assert (result.outcome, result.reason) == (Outcome.SUBMISSION_UNCONFIRMED, "no_response")
    assert site.posts == ["POST /send"]


def test_connection_dropped_after_sending():
    result, site = submit_page(forms.simple_form(), send=lambda: None)
    assert (result.outcome, result.reason) == (Outcome.SUBMISSION_UNCONFIRMED, "no_response")
    assert site.posts == ["POST /send"]


@pytest.mark.parametrize("status", [307, 308])
def test_redirect_that_would_resend_is_not_followed(status):
    result, site = submit_page(forms.simple_form(), send=(status, {"Location": "/again"}, ""),
                               extra={"/again": THANKS})
    assert (result.outcome, result.reason) == (
        Outcome.SUBMISSION_UNCONFIRMED, "redirect_not_followed")
    assert site.posts == ["POST /send"]
    assert not any("/again" in r for r in site.requests)


def test_redirect_to_another_origin_after_sending():
    with serve({"/": THANKS}) as other:
        result, site = submit_page(forms.simple_form(), send=redirect(other.url + "/"))
        assert (result.outcome, result.reason) == (
            Outcome.SUBMISSION_UNCONFIRMED, "redirect_to_unexpected_origin")
        assert other.requests == []
    assert len(site.posts) == 1


# --- Rejected by the server --------------------------------------------------


@pytest.mark.parametrize("status", [200, 400, 422])
def test_visible_validation_errors(status):
    body = "<p role='alert'>Please enter a valid phone number.</p>"
    result, site = submit_page(forms.simple_form(), send=(status, {}, body))
    assert (result.outcome, result.reason) == (
        Outcome.VALIDATION_FAILED, "site_rejected_input"), result
    assert len(site.posts) == 1


@pytest.mark.parametrize("status", [403, 429])
def test_submission_refused(status):
    result, site = submit_page(forms.simple_form(), send=(status, {}, "Access denied"))
    assert (result.outcome, result.reason) == (
        Outcome.BLOCKED, f"submission_refused_http_{status}")
    assert len(site.posts) == 1


# --- Duplicate prevention ----------------------------------------------------


def test_page_that_would_send_three_times_gets_nothing():
    html = with_script(FORM + """
        form.addEventListener('submit', event => {
            event.preventDefault();
            const body = () => new URLSearchParams(new FormData(form));
            const send = () => fetch('/send', {method: 'POST', body: body()});
            send(); send(); send();
        });
    """)
    result, site = submit_page(html)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "script_handled_form"), result
    assert site.posts == [] and result.requests_transmitted == 0


def test_button_that_would_double_click_itself():
    html = with_script(FORM + """
        const button = form.querySelector('button');
        let again = true;
        button.addEventListener('click', () => {
            if (again) { again = false; setTimeout(() => button.click(), 0); button.click(); }
        });
    """)
    result, site = submit_page(html)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "script_handled_form"), result
    assert site.posts == []


def test_second_submit_call_is_refused():
    with serve(forms.dealership(forms.simple_form(), {"/send": THANKS})) as site:
        url = site.url + "/car"

        def work():
            with open_browser(config_for(url), parse_origin(url), SubmissionGuard) as session:
                session.goto(url)
                form = find_inquiry_form(session, forms.TITLE)
                plan = plan_fill(form.fields, SYNTHETIC_CONTACT)
                lock_network(session)
                baseline = record_form(session, form, plan)
                fill_form(session, form, plan)
                prepared = prepare_submission(session, form, plan, baseline)
                submit_once(session, prepared)
                session.pause(800)
                with pytest.raises(Blocked, match="submission_already_attempted"):
                    submit_once(session, prepared)
                with pytest.raises(Blocked, match="submission_permit_refused"):
                    session.guard.arm(prepared.permit)
                # The page sending to the same address again gets nowhere.
                session.page.evaluate(
                    "() => fetch('/send', {method: 'POST', body: 'a=1'}).catch(() => {})")
                session.pause(300)
                return session.guard.transmissions, session.guard.duplicates_blocked

        assert run_in_thread(work) == (1, 1)
    assert site.posts == ["POST /send"]


# --- Nothing leaves before or besides the one submission ---------------------


def test_data_sent_while_typing_is_stopped():
    result, site = submit_page(forms.LEAKY_FORM)
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts == ["POST /send"]
    assert [r for r in site.requests if "leak" in r] == []
    assert not any("test.lead" in unquote_plus(r) for r in site.requests)


def test_page_that_submits_itself_while_typing():
    result, site = submit_page(forms.SELF_SUBMITTING_FORM)
    assert site.posts == ["POST /send"], result
    assert result.isolation["submissions_prevented"] > 0
    assert result.outcome == Outcome.CONFIRMED


@pytest.mark.parametrize("tamper", [
    "form.insertAdjacentHTML('beforeend', '<input type=hidden name=extra value=1>')",
    "form.action = '/other'",
    "form.querySelector('[name=email]').value = 'someone.else@example.com'",
], ids=["extra_field", "new_destination", "changed_value"])
def test_page_that_would_alter_the_request_at_the_last_moment(tamper):
    html = with_script(FORM + f"form.addEventListener('submit', () => {{ {tamper}; }});")
    result, site = submit_page(html, extra={"/other": THANKS})
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "script_handled_form"), result
    assert site.posts == []
    assert result.requests_transmitted == 0 and result.submitted is False


def test_page_that_would_only_show_a_success_message():
    html = with_script(FORM + """
        form.addEventListener('submit', event => {
            event.preventDefault();
            form.insertAdjacentHTML('afterend', '<p>Your message has been sent.</p>');
        });
    """)
    result, site = submit_page(html)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "script_handled_form"), result
    assert site.posts == [] and result.site_acknowledged is False


# --- Checks before submitting: nothing is sent -------------------------------


def not_sent(form_html, outcome, reason, **kwargs):
    result, site = submit_page(form_html, **kwargs)
    assert (result.outcome, result.reason) == (outcome, reason), result
    assert site.posts == []
    assert result.submission_attempts == 0 and result.submitted is False
    return result


@pytest.mark.parametrize(("attributes", "reason"), [
    ('action="/send" method="get"', "unsupported_method"),
    ('action="/send"', "unsupported_method"),
    ('action="/send" method="post" enctype="multipart/form-data"', "unsupported_encoding"),
    ('action="/send" method="post" target="_blank"', "unsupported_form_target"),
    ('action="http://collector.example/x" method="post"', "form_sends_to_other_origin"),
])
def test_unexpected_form_settings(attributes, reason):
    not_sent(forms.simple_form(attributes=attributes), Outcome.BLOCKED, reason)


@pytest.mark.parametrize(("html", "reason"), [
    (forms.simple_form().replace('type="submit"', 'type="submit" formaction="/other"'),
     "button_overrides_form_action"),
    (forms.simple_form('<button type="submit" name="alt">Something else</button>'),
     "no_single_submit_button"),
])
def test_unexpected_buttons(html, reason):
    not_sent(html, Outcome.BLOCKED, reason)


def on_typing(action: str) -> str:
    return with_script(FORM + (
        "form.querySelector('[name=message]').addEventListener('input', "
        f"() => {{ {action}; }});"))


def test_destination_changed_while_typing():
    not_sent(on_typing("form.action = 'http://collector.example/x'"),
             Outcome.BLOCKED, "form_sends_to_other_origin")


def test_page_ticking_a_box_while_typing():
    html = forms.simple_form("<label><input type='checkbox' name='m'> Send me offers</label>")
    script = "form.querySelector('[name=m]').checked = true"
    not_sent(with_script(FORM + "form.querySelector('[name=message]')"
                         f".addEventListener('input', () => {{ {script}; }});", html),
             Outcome.BLOCKED, "checkbox_ticked_by_page")


def test_page_rewriting_a_value_while_typing():
    not_sent(on_typing("form.querySelector('[name=email]').value = 'x@example.com'"),
             Outcome.VALIDATION_FAILED, "value_changed_by_page")


def test_mandatory_consent():
    html = forms.simple_form(
        "<label><input type='checkbox' name='terms' required> I accept the terms</label>")
    result = not_sent(html, Outcome.CONSENT_REQUIRED, "mandatory_consent_not_accepted")
    assert result.consent_required == ["I accept the terms"]
    assert result.filled_fields == []  # nothing was even typed


def test_unfillable_required_field():
    html = forms.simple_form("<label>ZIP <input name='zip' required></label>")
    not_sent(html, Outcome.VALIDATION_FAILED, "unmapped_required_field")


def test_ambiguous_forms():
    not_sent(forms.simple_form() * 2, Outcome.NOT_FOUND, "ambiguous_inquiry_form")


def test_captcha():
    not_sent(forms.simple_form("<div class='g-recaptcha'></div>"), Outcome.BLOCKED, "captcha")


def test_captcha_appearing_while_typing():
    not_sent(on_typing("document.body.insertAdjacentHTML('beforeend', '<p>Are you a robot</p>')"),
             Outcome.BLOCKED, "captcha")


def test_access_denied_homepage():
    with serve({"/": (403, {}, "Access denied")}) as site:
        url = site.url + "/"
        result = run_in_thread(runner.run, url, config_for(url))
    assert result.outcome == Outcome.BLOCKED and site.posts == []


# --- Authorization -----------------------------------------------------------


@pytest.mark.parametrize("submit_hosts", [frozenset(), frozenset({"127.0.0.1:1"})],
                         ids=["none", "other_port"])
def test_submission_needs_its_own_authorization(submit_hosts):
    result, site = submit_page(forms.simple_form(), authorized_submit_hosts=submit_hosts)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "submission_not_authorized")
    assert site.requests == []  # refused before any browsing


def test_submit_authorization_does_not_grant_access():
    result, site = submit_page(forms.simple_form(), authorized_hosts=frozenset())
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "unauthorized_host")
    assert site.requests == []


def test_modes_cannot_be_combined():
    result, site = submit_page(forms.simple_form(), form_test=True)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "conflicting_modes")
    assert site.requests == []


def test_form_test_browser_cannot_be_used_to_submit():
    assert not hasattr(NetworkGuard, "arm") and not hasattr(NetworkGuard, "lock")
    with serve({"/": page("x")}) as site:
        def work():
            config = config_for(site.url, submit_local=False, form_test=True)
            with open_browser(config, parse_origin(site.url)) as session:
                session.goto(site.url + "/")
                session.isolate()
                with pytest.raises(Blocked, match="not_in_submission_mode"):
                    lock_network(session)
                return session.guard.sealed

        assert run_in_thread(work) is True


def test_nothing_is_typed_if_the_lock_cannot_be_verified(monkeypatch):
    monkeypatch.setattr(Session, "_request_is_refused", lambda self: False)
    result = not_sent(forms.simple_form(), Outcome.BLOCKED, "isolation_not_established")
    assert result.filled_fields == []


# --- Failures around the submission, and cleanup -----------------------------


def explode(*args, **kwargs):
    raise RuntimeError("boom")


def test_failure_after_sending_is_never_a_plain_error(monkeypatch):
    def fail_after_traffic(session, before):
        session.pause(800)  # the submission goes out
        explode()

    monkeypatch.setattr(runner, "verify_confirmation", fail_after_traffic)
    result, site = submit_page(forms.simple_form())
    assert result.outcome == Outcome.SUBMISSION_UNCONFIRMED, result
    assert result.reason.startswith("failure_after_transmission")
    assert site.posts == ["POST /send"] and result.submitted is True


def test_failure_before_sending_is_an_error(monkeypatch):
    monkeypatch.setattr(runner, "prepare_submission", explode)
    result, site = submit_page(forms.simple_form())
    assert result.outcome == Outcome.ERROR, result
    assert site.posts == [] and result.submitted is False


@pytest.mark.parametrize("fail", [False, True], ids=["success", "failure"])
def test_browser_is_closed(monkeypatch, fail):
    browsers = []
    original = runner.lock_network

    def remember(session):
        browsers.append(session.browser)
        original(session)

    monkeypatch.setattr(runner, "lock_network", remember)
    if fail:
        monkeypatch.setattr(runner, "verify_confirmation", explode)

    def work():
        with serve(forms.dealership(forms.simple_form(), {"/send": THANKS})) as site:
            runner.run(site.url + "/", config_for(site.url))
        return browsers[0].is_connected()

    assert run_in_thread(work) is False
