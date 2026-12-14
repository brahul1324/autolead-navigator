"""Vehicle identifiers, trusted form inspection and confirmation accuracy.

As in the security tests, an independent observer checks what actually arrived.
"""

from dataclasses import replace

import fixture_forms as forms
import pytest
from fixture_sites import page
from test_autolead_security import EXPECTED, THANKS, hidden, refused, script, sent_pairs, submit

from autolead.identifiers import VehicleFacts, corroborated, url_identifiers, vehicle_facts
from autolead.models import Outcome

VIN = "1HGCM82633A004352"
OTHER_VIN = "5YJSA1E26HF000337"
STOCK = "HM4821"
DETAILS = f"<p>VIN: {VIN}</p><p>Stock #: {STOCK}</p>"
FACTS = VehicleFacts(
    url_ids=frozenset({"v-1042"}), vins=frozenset({VIN}), stocks=frozenset({STOCK}))


# --- which hidden fields name the selected vehicle ---------------------------


@pytest.mark.parametrize(("name", "value"), [
    ("vin", VIN), ("VIN", VIN.lower()), ("vehicle_vin", VIN), ("stock_number", STOCK),
    ("stockNo", STOCK), ("stock", STOCK), ("vehicle_id", "v-1042"), ("inventory_id", "v-1042"),
    ("unit", STOCK), ("vehicle[id]", "v-1042"),
])
def test_identifier_matching_the_vehicle_is_recognised(name, value):
    assert corroborated(name, value, FACTS)


@pytest.mark.parametrize(("name", "value"), [
    ("vin", OTHER_VIN),  # another vehicle
    ("vin", STOCK),  # not shaped like a VIN
    ("stock", "ZZ9999"),
    ("vehicle_id", "v-9999"),
    ("token", "v-1042"),  # right value, but the name is not about a vehicle
    ("csrf_token", VIN),
    ("marketing_opt_in", STOCK),
    ("id", "v-1042"),
    ("number", STOCK),
    ("vehicle_id", "v-1042 OR 1"),
    ("vehicle_email", VIN),
])
def test_anything_else_is_not(name, value):
    assert not corroborated(name, value, FACTS)


def test_a_word_without_a_digit_identifies_nothing():
    assert not corroborated("vehicle", "details", VehicleFacts(url_ids=frozenset({"details"})))


RANGE = VehicleFacts(
    url_ids=frozenset({"ridge-runner"}), title="2027 Orvale Ridge Runner",
    other_titles=("2027 Orvale Peak Hauler",))


def test_model_name_that_picks_out_the_selected_vehicle_is_recognised():
    assert corroborated("model", "ridge-runner", RANGE)


@pytest.mark.parametrize(("value", "facts"), [
    ("orvale", replace(RANGE, url_ids=frozenset({"orvale"}))),  # fits both vehicles
    ("details", replace(RANGE, url_ids=frozenset({"details"}))),  # not in the name
    ("ridge-runner", replace(RANGE, url_ids=frozenset())),  # not in the link
    ("ridge-runner", replace(RANGE, other_titles=())),  # nothing to tell it apart from
    ("peak-hauler", replace(RANGE, url_ids=frozenset({"peak-hauler"}))),  # another vehicle
], ids=["shared_word", "generic_word", "not_in_link", "only_vehicle", "other_vehicle"])
def test_other_words_are_not_identifiers(value, facts):
    assert not corroborated("model", value, facts)


def test_only_the_end_of_the_address_and_vehicle_parameters_count():
    found = url_identifiers("http://127.0.0.1/dealer-77/new/v-1042?ref=ad9&stock=HM4821&s=abc1")
    assert found == {"v-1042", "HM4821"}


def test_page_text_with_two_vehicles_proves_neither():
    facts = vehicle_facts("http://127.0.0.1/car", f"VIN: {VIN} Similar: VIN: {OTHER_VIN}")
    assert facts.vins == frozenset()


@pytest.mark.parametrize(("name", "value"), [("vin", VIN), ("stock_number", STOCK)])
def test_corroborated_identifier_is_sent_without_any_setup(name, value):
    result, site = submit(DETAILS + forms.simple_form(hidden(name, value)))
    assert result.outcome == Outcome.CONFIRMED, result
    assert sent_pairs(site) == [*EXPECTED, (name, value)]


@pytest.mark.parametrize("html", [
    DETAILS + forms.simple_form(hidden("vin", OTHER_VIN)),
    DETAILS + forms.simple_form(hidden("token", VIN)),
    forms.simple_form(hidden("vin", VIN)),  # nothing on the page corroborates it
    DETAILS + f"<p>VIN: {OTHER_VIN}</p>" + forms.simple_form(hidden("vin", VIN)),
    DETAILS + forms.simple_form(hidden("vin", VIN) + hidden("session", "a8f3k2")),
], ids=["other_vehicle", "wrong_name", "uncorroborated", "two_vehicles", "extra_token"])
def test_unproven_hidden_values_stay_blocked(html):
    refused(html, "hidden_field_not_permitted")


def test_identifier_changed_while_typing_is_refused():
    html = DETAILS + script(
        "form.querySelector('[name=message]').addEventListener('input', "
        f"() => {{ form.querySelector('[name=vin]').value = '{OTHER_VIN}'; }});",
        forms.simple_form(hidden("vin", VIN)))
    refused(html, "hidden_value_changed")


# --- the page cannot lie about its form --------------------------------------


@pytest.mark.parametrize("tamper", [
    # Hide the extra hidden field from anything that asks the page's own functions.
    "const real = Array.from; Array.from = (x, f) => real(x, f).filter("
    "i => !(i && (i.name === 'optin' || i[0] === 'optin')));",
    "const Real = FormData; window.FormData = function (f) { const d = new Real(f); "
    "d.delete('optin'); return d; };",
], ids=["array_from", "form_data"])
def test_replaced_page_functions_do_not_hide_a_field(tamper):
    refused(script(tamper, forms.simple_form(hidden("optin", "yes"))),
            "hidden_field_not_permitted")


def test_replaced_page_functions_do_not_disturb_an_honest_form():
    result, site = submit(script("window.FormData = function () { return []; };"))
    assert result.outcome == Outcome.CONFIRMED, result
    assert sent_pairs(site) == EXPECTED


@pytest.mark.parametrize("code", [
    "document.addEventListener('click', () => {});",
    "document.body.addEventListener('click', () => {});",
    "window.addEventListener('click', () => {});",
    "window.addEventListener('click', () => {}, true);",
], ids=["document", "body", "window", "window_capture"])
def test_click_handler_outside_the_form_is_refused(code):
    refused(script(code), "script_handled_form")


# --- confirmation comes from the answer to the submission, nowhere else ------


def test_success_text_in_another_frame_is_not_confirmation():
    # The answer says nothing; a frame beside the form already claims success later.
    html = forms.simple_form() + "<iframe src='/ad'></iframe>"
    result, site = submit(html, send=page("<p>Welcome.</p>"), extra={"/ad": THANKS})
    assert len(site.posts) == 1
    assert result.outcome == Outcome.SUBMISSION_UNCONFIRMED, result
    assert not result.site_acknowledged


def test_answer_that_loads_no_page_is_not_confirmation():
    result, site = submit(forms.simple_form(), send=(204, {}, ""))
    assert len(site.posts) == 1
    assert result.outcome == Outcome.SUBMISSION_UNCONFIRMED, result
    assert result.http_response_received and not result.site_acknowledged


def test_acknowledgment_on_the_answering_page_is_reported_as_the_sites_claim():
    result, _ = submit(forms.simple_form(), send=THANKS)
    assert result.outcome == Outcome.CONFIRMED, result
    assert result.site_acknowledged and result.receiver_receipt == "not_verified"
