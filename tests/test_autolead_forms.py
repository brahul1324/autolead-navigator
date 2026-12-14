"""Integration tests for form detection and offline filling, in real headless Chromium.

All sites are local. Nothing is submitted: FORM_READY is not an inquiry success.
"""

import json
from urllib.parse import unquote_plus

import fixture_forms as forms
import pytest
from fixture_sites import page, run_in_thread, serve
from flask import request

from autolead import runner
from autolead.browser import Session, open_browser
from autolead.cli import main
from autolead.config import Config
from autolead.filling import fill_form, plan_fill
from autolead.forms import find_inquiry_form
from autolead.models import SYNTHETIC_CONTACT, Outcome
from autolead.safety import parse_origin
from simulator.scenarios import SCENARIOS

CONTACT_DATA = ("test.lead", "2025550100", "Technical assignment", "Test Lead")


def config_for(url: str, **overrides) -> Config:
    settings = {"content_wait_s": 2.0, "step_timeout_s": 10.0, "form_test": True} | overrides
    return Config(authorized_hosts=frozenset({parse_origin(url).host_port}), **settings)


def form_test(url: str, **overrides):
    return run_in_thread(runner.run, url, config_for(url, **overrides))


def form_test_page(form_html: str, extra: dict | None = None):
    with serve(forms.dealership(form_html, extra)) as site:
        return form_test(site.url + "/"), site


def fields_by_name(result):
    return {f["field"]: (f["role"], f["action"]) for f in result.field_mapping}


def inspect_filled(form_html: str, script: str):
    """Run the real steps, then read the page before the browser is discarded."""
    with serve(forms.dealership(form_html)) as site:
        def work():
            url = site.url + "/car"
            with open_browser(config_for(url), parse_origin(url)) as session:
                session.goto(url)
                found = find_inquiry_form(session, forms.TITLE)
                plan = plan_fill(found.fields, SYNTHETIC_CONTACT)
                session.isolate()
                fill_form(session, found, plan)
                return found.frame.evaluate(script)

        return run_in_thread(work)


VALUES = "() => Object.fromEntries(Array.from(document.querySelectorAll('input,select,textarea'))" \
         ".map(e => [e.name || e.id || e.getAttribute('aria-label'), " \
         "e.type === 'checkbox' ? e.checked : e.value]))"


# --- Against the simulator ---------------------------------------------------

READY = (Outcome.FORM_READY, "filled_offline_not_submitted")
EXPECTED = {
    "standard": (*READY, "inline"),
    "dropdown": (*READY, "inline"),
    "js-inventory": (*READY, "inline"),
    "layout-table": (*READY, "inline"),
    "layout-list": (*READY, "inline"),
    "modal": (*READY, "modal"),
    "iframe": (*READY, "iframe"),
    "required-fields": (Outcome.CONSENT_REQUIRED, "mandatory_consent_not_accepted", "inline"),
    "slow": (*READY, "inline"),
    # These three differ only at submission time, which never happens.
    "validation-error": (*READY, "inline"),
    "server-error": (*READY, "inline"),
    "unconfirmed": (*READY, "inline"),
    "no-inventory": (Outcome.NOT_FOUND, "no_inventory_link", None),
    "empty-inventory": (Outcome.NOT_FOUND, "empty_inventory", None),
    "captcha": (Outcome.BLOCKED, "captcha", None),
}


def test_every_scenario_has_a_form_expectation():
    assert EXPECTED.keys() == SCENARIOS.keys()


@pytest.fixture
def server_log(app):
    """Record method, full address and body of everything the simulator receives."""
    log = []
    app.before_request(lambda: log.append(
        (request.method, unquote_plus(request.full_path), request.get_data(as_text=True))))
    return log


@pytest.mark.parametrize("scenario_id", EXPECTED)
def test_simulator_form(server_log, live_url, leads, scenario_id):
    result = form_test(f"{live_url}/d/{scenario_id}/")
    outcome, reason, location = EXPECTED[scenario_id]
    assert (result.outcome, result.reason, result.form_location) == (outcome, reason, location), (
        result)

    if location:
        assert result.stages == [
            "form_detected", "fields_mapped", "network_isolated", "filled_offline"]
        contact_fields = [f for f in SCENARIOS[scenario_id].fields if f.kind != "consent"]
        assert len(result.filled_fields) == len(contact_fields)
        assert result.isolation["verified"]
    else:
        assert result.stages == [] and result.filled_fields == []

    # No lead, no POST, and no contact data reached the server in any form.
    assert result.submitted is False
    assert leads == []
    assert all(method in ("GET", "HEAD") for method, _, _ in server_log)
    received = " ".join(address + body for _, address, body in server_log)
    assert [item for item in CONTACT_DATA if item in received] == []
    assert not any("isolation-probe" in address for _, address, _ in server_log)


def test_consent_is_reported_separately(live_url):
    result = form_test(f"{live_url}/d/required-fields/")
    assert result.consent_required == ["I agree to be contacted about this inquiry"]
    mapping = fields_by_name(result)
    assert mapping["I agree to be contacted about this inquiry"] == ("consent", "skip")
    assert mapping["Preferred Contact Method"] == ("dropdown", "select")
    assert mapping["Purchase Timeframe"] == ("dropdown", "select")


def test_discovery_mode_is_unchanged(live_url):
    result = form_test(f"{live_url}/d/standard/", form_test=False)
    assert result.outcome == Outcome.VEHICLE_FOUND
    assert result.mode == "discovery"
    assert result.stages == [] and result.isolation is None


# --- Independently structured layouts ----------------------------------------


def test_autocomplete_layout_picks_inquiry_form_among_decoys():
    result, _ = form_test_page(forms.AUTOCOMPLETE_LAYOUT)
    assert result.outcome == Outcome.FORM_READY, result
    assert [f["role"] for f in result.field_mapping] == [
        "first_name", "last_name", "email", "phone", "message", "marketing"]
    assert len(result.filled_fields) == 5


def test_decoys_and_hidden_fields_stay_empty():
    values = inspect_filled(forms.AUTOCOMPLETE_LAYOUT, VALUES)
    assert values["q1"] == "Test"
    assert values["q2"] == "Lead"
    assert values["q3"] == "test.lead@example.com"
    assert values["q4"] == "2025550100"
    assert values["q5"].startswith("TEST LEAD")
    assert values["p"] is False  # pre-ticked marketing box was unticked
    assert values["website"] == "" and values["fax"] == ""  # hidden traps
    assert values["name"] == values["email"] == values["phone"] == values["pw"] == ""
    assert values["q"] == ""


def test_dynamic_table_layout_with_required_dropdowns():
    result, _ = form_test_page(forms.DYNAMIC_LAYOUT)
    assert result.outcome == Outcome.FORM_READY, result
    values = inspect_filled(forms.DYNAMIC_LAYOUT, VALUES)
    assert values["x1"] == "Test"
    assert values["customerLastName"] == "Lead"
    assert values["emailAddr"] == "test.lead@example.com"
    assert values["dayPhone"] == "2025550100"
    assert values["contactPreference"] == "e"
    assert values["purchaseTimeline"] == "ns"
    assert values["colour"] == ""  # optional dropdown untouched


def test_popup_with_full_name_field():
    result, _ = form_test_page(forms.POPUP_LAYOUT)
    assert (result.outcome, result.form_location) == (Outcome.FORM_READY, "modal"), result
    assert fields_by_name(result)["Full Name*"] == ("full_name", "fill")


def test_nested_same_origin_iframe():
    result, _ = form_test_page('<iframe src="/frame"></iframe>',
                               {"/frame": page(forms.simple_form())})
    assert (result.outcome, result.form_location) == (Outcome.FORM_READY, "iframe"), result


# --- Rejected forms ----------------------------------------------------------


def rejected(form_html, extra=None):
    result, site = form_test_page(form_html, extra)
    assert result.filled_fields == []
    assert "filled_offline" not in result.stages
    return result, site


def test_two_equally_likely_forms_are_ambiguous():
    result, _ = rejected(forms.simple_form() + forms.simple_form())
    assert (result.outcome, result.reason) == (Outcome.NOT_FOUND, "ambiguous_inquiry_form")


def test_only_unrelated_forms_is_not_found():
    result, _ = rejected(forms.DECOYS)
    assert (result.outcome, result.reason) == (Outcome.NOT_FOUND, "no_inquiry_form")


@pytest.mark.parametrize(("extra", "reason"), [
    ("<label>ZIP Code <input name='zip' required></label>", "unmapped_required_field"),
    ("<label>Social Security Number <input name='n' required></label>",
     "sensitive_required_field"),
    ("<label>State <select name='st' required><option value=''>-</option>"
     "<option>Ohio</option></select></label>", "no_neutral_dropdown_option"),
])
def test_required_field_without_safe_value_stops_before_typing(extra, reason):
    result, _ = rejected(forms.simple_form(extra))
    assert (result.outcome, result.reason) == (Outcome.VALIDATION_FAILED, reason)
    assert result.stages == ["form_detected", "fields_mapped"]


def test_value_the_page_will_not_accept():
    html = forms.simple_form().replace('name="phone"', 'name="phone" pattern="[A-Z]+"')
    result, _ = form_test_page(html)
    assert (result.outcome, result.reason) == (Outcome.VALIDATION_FAILED, "value_not_accepted")


def test_unsupported_consent_is_left_unticked():
    html = forms.simple_form(
        "<label><input type='checkbox' name='terms' required> I accept the terms</label>")
    result, _ = form_test_page(html)
    assert result.outcome == Outcome.CONSENT_REQUIRED
    assert result.consent_required == ["I accept the terms"]
    assert inspect_filled(html, VALUES)["terms"] is False


def test_captcha_on_vehicle_page_blocks():
    result, _ = rejected(forms.simple_form("<div class='h-captcha'></div>"))
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "captcha")


def test_captcha_appearing_in_popup_blocks():
    html = forms.POPUP_LAYOUT.replace(
        "style.display = 'block';",
        "style.display = 'block', document.getElementById('box')"
        ".insertAdjacentHTML('beforeend', '<p>Verify you are human</p>');")
    result, _ = rejected(html)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "captcha")


def test_cross_origin_frame_is_never_loaded_or_filled():
    with serve({"/frame": page(forms.simple_form())}) as other:
        result, _ = rejected(f'<iframe src="{other.url}/frame"></iframe>')
        assert result.outcome == Outcome.NOT_FOUND
        assert result.reason == "no_inquiry_form_cross_origin_frame_present"
        assert other.requests == []


@pytest.mark.parametrize("attributes", [
    'action="http://collector.example/lead" method="post"',
    'action="http://127.0.0.1:1/lead"',
])
def test_form_sending_elsewhere_is_blocked(attributes):
    result, _ = rejected(forms.simple_form(attributes=attributes))
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "form_sends_to_other_origin")


# --- Network isolation -------------------------------------------------------


def test_typing_triggers_requests_but_none_arrive():
    result, site = form_test_page(forms.LEAKY_FORM)
    assert result.outcome == Outcome.FORM_READY, result
    assert [r for r in site.requests if "leak" in r] == []
    assert not any(item in unquote_plus(r) for r in site.requests for item in CONTACT_DATA)

    # The page really did try, and the attempts were refused.
    refused = " ".join(result.isolation["requests_refused"])
    for kind in ("fetch", "xhr", "image", "script"):
        assert f"/leak-{kind}" in refused
    # Only paths are recorded, never the typed values.
    assert not any(item in json.dumps(result.to_dict()) for item in CONTACT_DATA)


def test_pages_cannot_submit_while_being_filled():
    result, site = form_test_page(forms.SELF_SUBMITTING_FORM)
    assert result.outcome == Outcome.FORM_READY, result
    assert not any("/send" in r or r.startswith("POST") for r in site.requests)
    assert result.isolation["submissions_prevented"] > 0


def test_navigating_away_while_typing_sends_nothing():
    html = forms.simple_form() + (
        "<script>document.querySelector('[name=email]').addEventListener('input', "
        "e => location.href = '/leak-nav?v=' + e.target.value)</script>")
    result, site = form_test_page(html)
    assert result.outcome in (Outcome.FORM_READY, Outcome.ERROR)
    assert [r for r in site.requests if "leak" in r] == []


def test_browser_has_no_direct_network_even_without_the_guard():
    """If a request slipped past the guard, it would still go nowhere."""
    with serve({"/": page("hello")}) as site:
        def work():
            with open_browser(config_for(site.url), parse_origin(site.url)) as session:
                session.context.unroute_all()  # remove the guard completely
                with pytest.raises(Exception, match="net::ERR"):
                    session.page.goto(site.url + "/direct", timeout=5000)
                return session.proxy.attempts

        assert run_in_thread(work) > 0  # it went to the black hole
        assert site.requests == []


def test_network_stays_cut_after_isolation():
    with serve({"/": page("hello")}) as site:
        def work():
            with open_browser(config_for(site.url), parse_origin(site.url)) as session:
                session.goto(site.url + "/")
                session.isolate()
                session.context.set_offline(False)  # even if offline mode were lifted
                session.page.evaluate("() => fetch('/after').catch(() => {})")
                session.pause(300)
                return session.guard.sealed

        assert run_in_thread(work) is True
        assert site.requests == ["GET /"]
        assert not hasattr(runner.Session, "unseal")


def test_nothing_is_typed_if_isolation_cannot_be_verified(monkeypatch):
    monkeypatch.setattr(Session, "_request_is_refused", lambda self: False)
    monkeypatch.setattr(runner, "fill_form", lambda *a: pytest.fail("typed without isolation"))
    result, _ = form_test_page(forms.simple_form())
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "isolation_not_established")
    assert result.stages == ["form_detected", "fields_mapped"]


@pytest.mark.parametrize("fail", [False, True], ids=["normal", "error_while_filling"])
def test_isolated_browser_is_discarded(monkeypatch, fail):
    sessions = []
    original = Session.isolate

    def remember(self):
        sessions.append(self)
        original(self)

    monkeypatch.setattr(Session, "isolate", remember)
    if fail:
        def explode(*args):
            raise RuntimeError("boom")

        monkeypatch.setattr(runner, "fill_form", explode)

    def work():
        with serve(forms.dealership(forms.simple_form())) as site:
            result = runner.run(site.url + "/", config_for(site.url))
        return result.outcome, sessions[0].browser.is_connected()

    outcome, connected = run_in_thread(work)
    assert outcome == (Outcome.ERROR if fail else Outcome.FORM_READY)
    assert connected is False


# --- Command line ------------------------------------------------------------


def test_cli_form_test(live_url, capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AUTHORIZED_HOSTS", raising=False)
    host_port = live_url.removeprefix("http://")
    code = run_in_thread(
        main, [f"{live_url}/d/modal/", "--authorize", host_port, "--form-test"])
    output = json.loads(capsys.readouterr().out)
    assert code == 0
    assert output["outcome"] == "FORM_READY"
    assert output["submitted"] is False
