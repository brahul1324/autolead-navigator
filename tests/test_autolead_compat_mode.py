"""Compatibility mode (Phase 9): what it allows, and what it must still refuse.

An independent observer (tests/observer.py) checks what really arrived. Wherever
something may be sent, the bytes are written out by hand, not by the tool's encoder.
"""

from dataclasses import replace
from urllib.parse import parse_qsl

import fixture_forms as forms
import pytest
from fixture_sites import page, run_in_thread
from observer import observe
from test_autolead_security import (
    EXPECTED,
    EXPECTED_BODY,
    FORM,
    THANKS,
    config_for,
    hidden,
    sent_pairs,
)

from autolead import runner
from autolead.identifiers import VehicleFacts, corroborated, unnamed_vehicle_id
from autolead.models import SYNTHETIC_CONTACT, Blocked, Outcome
from autolead.payload import is_session_token
from autolead.submit import Permit, headers_allowed

JSON_OK = (200, {"Content-Type": "application/json"}, '{"ok": true}')
TOKEN = "tok9Xk82Lq0PvT5n"


def submit(form_html, send=THANKS, extra=None, compat=True, **overrides):
    with observe(forms.dealership(form_html, {"/send": send, **(extra or {})})) as site:
        url = site.url + "/"
        config = config_for(url, compatibility=compat, **overrides)
        result = run_in_thread(runner.run, url, config)
    return result, site


def fetching(extra_js="", then="document.body.insertAdjacentHTML('beforeend', '<p>Thank you, "
             "your inquiry has been received.</p>')", form_html=None):
    """The simple form, sent by a script instead of by the browser."""
    return (form_html or forms.simple_form()) + f"""<script>{FORM}
form.addEventListener('submit', async event => {{
  event.preventDefault();
  const data = new URLSearchParams(new FormData(form));
  {extra_js}
  const answer = await fetch('/send', {{method: 'POST', body: data}});
  if (answer.ok) {{ {then}; }}
}});</script>"""


# --- the mode is opt-in ---------------------------------------------------------


def test_default_mode_still_refuses_script_forms():
    result, site = submit(fetching(), compat=False)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "script_handled_form")
    assert site.posts == []


def test_form_hosts_need_compatibility_mode():
    with pytest.raises(Blocked, match="form_hosts_need_compatibility_mode"):
        runner.check_request(
            "http://127.0.0.1:5000/",
            config_for("http://127.0.0.1:5000/", compatibility=False,
                       authorized_form_hosts=frozenset({"127.0.0.1:5001"})))


# --- what a script may do -----------------------------------------------------------


def test_plain_form_is_unchanged_in_compatibility_mode():
    result, site = submit(forms.simple_form())
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts[0].body == EXPECTED_BODY and len(site.posts) == 1


def test_form_sent_by_fetch_arrives_exactly_once_and_unchanged():
    result, site = submit(fetching())
    assert result.outcome == Outcome.CONFIRMED, result
    assert result.site_acknowledged and result.receiver_receipt == "not_verified"
    assert len(site.posts) == 1 and site.partial == []
    assert site.posts[0].body == EXPECTED_BODY
    assert site.posts[0].headers["content-type"] == "application/x-www-form-urlencoded"
    assert sent_pairs(site) == EXPECTED


def test_page_wide_click_handlers_do_not_matter():
    html = forms.simple_form() + """<script>
document.addEventListener('click', () => {});
window.addEventListener('click', () => {}, true);
document.body.addEventListener('mousedown', () => {});</script>"""
    result, site = submit(html)
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts[0].body == EXPECTED_BODY


def test_validating_handler_that_submits_the_form_itself():
    html = forms.simple_form() + f"""<script>{FORM}
form.addEventListener('submit', event => {{ event.preventDefault(); form.submit(); }});</script>"""
    result, site = submit(html)
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts[0].body == EXPECTED_BODY


def test_xhr_with_anti_forgery_header_is_forwarded():
    html = forms.simple_form() + f"""<script>{FORM}
form.addEventListener('submit', event => {{
  event.preventDefault();
  const x = new XMLHttpRequest();
  x.open('POST', '/send');
  x.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
  x.setRequestHeader('X-CSRF-Token', '{TOKEN}');
  x.setRequestHeader('Content-Type', 'application/x-www-form-urlencoded');
  x.onload = () => document.body.insertAdjacentHTML('beforeend',
      '<p>Thank you, your inquiry has been received.</p>');
  x.send(new URLSearchParams(new FormData(form)).toString());
}});</script>"""
    result, site = submit(html)
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts[0].body == EXPECTED_BODY
    assert site.posts[0].headers["x-csrf-token"] == TOKEN
    assert site.posts[0].headers["x-requested-with"] == "XMLHttpRequest"


# --- what a script may NOT do, even in compatibility mode --------------------------


@pytest.mark.parametrize("extra", [
    "data.append('ts', '1');",  # a field of its own
    "data.delete('phone');",  # a field removed
    "data.set('email', 'other@example.com');",  # a value changed
], ids=["added", "removed", "changed"])
def test_a_request_that_differs_from_what_was_verified_is_refused(extra):
    result, site = submit(fetching(extra))
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "unexpected_submission_request")
    assert site.posts == [] and result.requests_transmitted == 0


def test_json_body_is_never_sent():
    html = forms.simple_form() + f"""<script>{FORM}
form.addEventListener('submit', event => {{
  event.preventDefault();
  fetch('/send', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify(Object.fromEntries(new FormData(form)))}});
}});</script>"""
    result, site = submit(html)
    assert result.outcome == Outcome.BLOCKED and site.posts == []


def test_unusual_header_is_refused():
    result, site = submit(fetching("data.append('x', '1');").replace(
        "method: 'POST', body: data", "method: 'POST', headers: {'X-Tracking': 'abc12345'}, "
        "body: data").replace("data.append('x', '1');", ""))
    assert result.outcome == Outcome.BLOCKED and site.posts == []


def test_anti_forgery_header_with_a_readable_value_is_refused():
    result, site = submit(fetching().replace(
        "method: 'POST', body: data", "method: 'POST', headers: {'X-CSRF-Token': 'yes'}, "
        "body: data"))
    assert result.outcome == Outcome.BLOCKED and site.posts == []


def test_duplicates_and_other_origins_are_refused():
    neighbour = "http://127.0.0.1:9/collect"  # nothing listens; the guard refuses first
    result, site = submit(fetching(
        "fetch('/send', {method: 'POST', body: data}); "
        f"fetch('{neighbour}', {{method: 'POST', body: data, mode: 'no-cors'}}); "
        f"navigator.sendBeacon('{neighbour}', data);"))
    # Exactly one inquiry left. The page awaits its LAST fetch, which was refused as a
    # duplicate, so it never shows a success message: the tool must not invent one.
    assert result.outcome == Outcome.SUBMISSION_UNCONFIRMED, result
    assert result.reason == "no_confirmation_evidence"
    assert len(site.posts) == 1 and result.requests_transmitted == 1
    assert site.posts[0].body == EXPECTED_BODY and site.partial == []
    assert not result.site_acknowledged and result.duplicate_requests_blocked >= 1


def test_success_claimed_before_the_server_answers_is_not_confirmation():
    html = forms.simple_form() + f"""<script>{FORM}
form.addEventListener('submit', event => {{
  event.preventDefault();
  document.body.insertAdjacentHTML('beforeend',
      '<p>Thank you, your inquiry has been received.</p>');
  fetch('/send', {{method: 'POST', body: new URLSearchParams(new FormData(form))}});
}});</script>"""
    result, site = submit(html, send=(500, {}, "error"))
    assert result.outcome == Outcome.SUBMISSION_UNCONFIRMED, result
    assert not result.site_acknowledged and result.http_response_received


def test_page_that_reports_success_but_the_server_never_answered():
    result, site = submit(fetching(), send=(204, {}, ""))
    # The page shows success only if the answer was ok: a 204 is ok, so it does, and
    # the site genuinely answered. This is the site's own claim, reported as such.
    assert result.outcome in (Outcome.CONFIRMED, Outcome.SUBMISSION_UNCONFIRMED)
    assert len(site.posts) == 1 and result.receiver_receipt == "not_verified"


def test_rerun_after_scripted_submission_is_a_duplicate():
    with observe(forms.dealership(fetching(), {"/send": THANKS})) as site:
        url = site.url + "/"
        config = config_for(url, compatibility=True)
        first = run_in_thread(runner.run, url, config)
        second = run_in_thread(runner.run, url, config)
    assert first.outcome == Outcome.CONFIRMED
    assert (second.outcome, second.reason) == (Outcome.BLOCKED, "duplicate_submission_prevented")
    assert len(site.posts) == 1


def test_consent_is_still_never_given():
    html = forms.simple_form(
        "<label><input type='checkbox' name='agree' required> I consent to marketing calls."
        "</label>")
    result, site = submit(html)
    assert result.outcome == Outcome.CONSENT_REQUIRED and site.posts == []


# --- session cookies and anti-forgery tokens --------------------------------------


def test_session_token_in_the_form_is_sent_back_unchanged():
    result, site = submit(forms.simple_form(hidden("csrfmiddlewaretoken", TOKEN)))
    assert result.outcome == Outcome.CONFIRMED, result
    assert sent_pairs(site) == [*EXPECTED, ("csrfmiddlewaretoken", TOKEN)]


@pytest.mark.parametrize(("name", "value"), [
    ("csrf_token", TOKEN), ("_token", TOKEN), ("authenticity_token", TOKEN),
    ("__RequestVerificationToken", TOKEN), ("nonce", TOKEN),
])
def test_token_names_recognised(name, value):
    assert is_session_token(name, value, SYNTHETIC_CONTACT)


@pytest.mark.parametrize(("name", "value"), [
    ("sms_consent", TOKEN),  # not a token name
    ("marketing_opt_in", TOKEN),
    ("csrf_token", "yes"),  # a readable value
    ("csrf_token", "abcdefgh"),  # no digit
    ("csrf_token", "12345678"),  # no letter
    ("csrf_token", "has space 9"),
    ("token", "test.lead@example.com"),  # contact data
])
def test_other_hidden_fields_are_not_session_tokens(name, value):
    assert not is_session_token(name, value, SYNTHETIC_CONTACT)


def test_token_changed_while_typing_is_refused():
    html = forms.simple_form(hidden("csrf_token", TOKEN)) + f"""<script>{FORM}
form.querySelector('[name=message]').addEventListener('input', () => {{
  form.querySelector('[name=csrf_token]').value = 'changed99XyZ'; }});</script>"""
    result, site = submit(html)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "hidden_value_changed")
    assert site.posts == []


def test_token_is_refused_in_the_default_mode():
    result, site = submit(forms.simple_form(hidden("csrf_token", TOKEN)), compat=False)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "hidden_field_not_permitted")


def test_marketing_opt_in_is_refused_even_in_compatibility_mode():
    result, site = submit(forms.simple_form(hidden("marketing_opt_in", "yes")))
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "hidden_field_not_permitted")
    assert site.posts == []


# --- vehicle identifiers under names that say nothing -------------------------------

FACTS = VehicleFacts(
    url_ids=frozenset({"LP-8841"}), other_url_ids=frozenset({"LP-8842"}),
    title="2027 Tarn Summit XL", other_titles=("2027 Tarn Summit",))


@pytest.mark.parametrize("name", ["p", "x", "v", "item", "ref"])
def test_vehicles_own_identifier_under_a_neutral_name(name):
    assert corroborated(name, "LP-8841", FACTS, loose=True)
    assert not corroborated(name, "LP-8841", FACTS)  # not in the default mode


@pytest.mark.parametrize(("name", "value"), [
    ("p", "LP-8842"),  # another vehicle
    ("p", "LP-9999"),  # not in the link
    ("marketing_opt_in", "LP-8841"),  # a name about something else
    ("email", "LP-8841"),
    ("sms", "LP-8841"),
    ("utm_source", "LP-8841"),
    ("promo", "LP-8841"),
    ("p", "details"),
])
def test_unnamed_identifier_rules_refuse_the_rest(name, value):
    assert not unnamed_vehicle_id(name, value, FACTS)


def test_identifier_shared_with_another_vehicle_is_refused():
    shared = replace(FACTS, other_url_ids=frozenset({"LP-8841"}))
    assert not unnamed_vehicle_id("p", "LP-8841", shared)


# --- headers and the permit ----------------------------------------------------------

ORIGIN = "http://127.0.0.1:5000"
REFERERS = (f"{ORIGIN}/car", f"{ORIGIN}/")
BASE = {"content-type": "application/x-www-form-urlencoded", "origin": ORIGIN}


def test_cookie_header_is_allowed_in_compatibility_mode_only():
    assert not headers_allowed({**BASE, "cookie": "sid=abc"}, ORIGIN, REFERERS)
    assert headers_allowed({**BASE, "cookie": "sid=abc"}, ORIGIN, REFERERS, compat=True)


@pytest.mark.parametrize("extra", [
    {"x-requested-with": "XMLHttpRequest"}, {"x-csrf-token": TOKEN},
])
def test_script_headers_only_when_scripted(extra):
    assert not headers_allowed({**BASE, **extra}, ORIGIN, REFERERS)
    assert headers_allowed({**BASE, **extra}, ORIGIN, REFERERS, scripted=True)


@pytest.mark.parametrize("extra", [
    {"x-requested-with": "Evil"}, {"x-csrf-token": "yes"}, {"x-tracking": "abc12345"},
])
def test_other_script_headers_never(extra):
    assert not headers_allowed({**BASE, **extra}, ORIGIN, REFERERS, scripted=True)


def test_permit_is_strict_unless_scripted():
    assert Permit.__dataclass_fields__["scripted"].default is False


# --- trusted inspection of a form on another origin ----------------------------------


def provider_form(vin="JT4RN81R5M0001234"):
    return (f"<form method='post' action='/lead'><input type='hidden' name='vehicle_vin' "
            f"value='{vin}'>"
            "<input name='first' aria-label='First name' required>"
            "<input name='last' aria-label='Last name' required>"
            "<input name='mail' aria-label='Email address' required>"
            "<input name='tel' aria-label='Phone number'>"
            "<textarea name='note' aria-label='Message'></textarea>"
            "<button type='submit'>Send request</button></form>")


def with_provider(
    authorize: bool, submit_allowed: bool = True, compat: bool = True, alias: str = "127.0.0.1"
):
    """`alias` "localhost" makes the provider a different SITE, which the browser may
    put in a separate process."""
    with observe({"/lead": THANKS, "/widget": page(provider_form())}) as partner:
        port = partner.url.rstrip("/").rsplit(":", 1)[1]
        host = f"{alias}:{port}"
        holder = forms.dealership(
            "<p>VIN: JT4RN81R5M0001234</p>"
            f"<iframe title='Contact' src='http://{host}/widget' width='400' height='400'>"
            "</iframe>", {})
        with observe(holder) as site:
            url = site.url + "/"
            settings = {
                "compatibility": compat,
                "authorized_form_hosts": frozenset({host}) if authorize else frozenset(),
            }
            if submit_allowed:
                base = config_for(url)
                settings["authorized_submit_hosts"] = base.authorized_submit_hosts | {host}
            result = run_in_thread(runner.run, url, config_for(url, **settings))
    return result, site, partner


def test_authorized_provider_form_is_filled_and_sent():
    result, site, partner = with_provider(authorize=True)
    assert result.outcome == Outcome.CONFIRMED, result
    assert site.posts == [] and len(partner.posts) == 1
    sent = dict(parse_qsl(partner.posts[0].body.decode("ascii")))
    assert sent["vehicle_vin"] == "JT4RN81R5M0001234" and sent["mail"] == "test.lead@example.com"


def test_provider_on_a_different_site_is_inspected_and_sent():
    result, site, partner = with_provider(authorize=True, alias="localhost")
    assert result.outcome == Outcome.CONFIRMED, result
    assert len(partner.posts) == 1 and site.posts == []
    assert partner.posts[0].headers["origin"].startswith("http://localhost:")


def test_provider_form_is_ignored_without_authorization():
    result, site, partner = with_provider(authorize=False)
    assert result.outcome == Outcome.NOT_FOUND, result
    assert partner.posts == [] and "lead" not in " ".join(partner.received)


def test_provider_needs_its_own_submit_permission():
    result, site, partner = with_provider(authorize=True, submit_allowed=False)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "submission_not_authorized")
    assert partner.posts == []
