"""Unit tests for form scoring and field mapping. No browser is started."""

from types import SimpleNamespace

import pytest

from autolead.filling import FillPlan, classify_field, fill_form, neutral_option, plan_fill
from autolead.forms import score_form
from autolead.models import SYNTHETIC_CONTACT, Blocked


def field(**values):
    info = {
        "ref": "r", "tag": "input", "type": "", "autocomplete": "", "label": "", "aria": "",
        "name": "", "id": "", "placeholder": "", "required": False, "visible": True,
        "enabled": True, "checked": False, "options": [],
    }
    return info | values


def select(label, *texts, **values):
    options = [{"value": "", "text": "Choose"}] + [{"value": t, "text": t} for t in texts]
    return field(tag="select", label=label, options=options, **values)


# --- Synthetic data ----------------------------------------------------------


def test_synthetic_contact_matches_the_specification():
    assert SYNTHETIC_CONTACT.first_name == "Test"
    assert SYNTHETIC_CONTACT.last_name == "Lead"
    assert SYNTHETIC_CONTACT.full_name == "Test Lead"
    assert SYNTHETIC_CONTACT.email == "test.lead@example.com"
    assert SYNTHETIC_CONTACT.phone == "2025550100"
    assert SYNTHETIC_CONTACT.message == (
        "TEST LEAD - Technical assignment testing only. Please disregard.")


# --- Field classification ----------------------------------------------------


@pytest.mark.parametrize(("values", "role"), [
    ({"autocomplete": "given-name"}, "first_name"),
    ({"autocomplete": "section-a family-name"}, "last_name"),
    ({"autocomplete": "name"}, "full_name"),
    ({"autocomplete": "email"}, "email"),
    ({"autocomplete": "tel"}, "phone"),
    ({"type": "email"}, "email"),
    ({"type": "tel"}, "phone"),
    ({"label": "First Name *"}, "first_name"),
    ({"label": "First"}, "first_name"),
    ({"label": "Surname"}, "last_name"),
    ({"label": "Your Name"}, "full_name"),
    ({"label": "Name:"}, "full_name"),
    ({"label": "E-mail"}, "email"),
    ({"label": "Mobile"}, "phone"),
    ({"label": "Questions?"}, "message"),
    ({"aria": "Family name"}, "last_name"),
    ({"name": "fname"}, "first_name"),
    ({"name": "customerLastName"}, "last_name"),
    ({"name": "contactEmail"}, "email"),
    ({"id": "day_phone"}, "phone"),
    ({"placeholder": "Full name"}, "full_name"),
    ({"tag": "textarea"}, "message"),
    ({"label": "ZIP code"}, "unknown"),
    ({"label": "Company name"}, "unknown"),
    ({"type": "number", "label": "Phone"}, "unknown"),
])
def test_field_roles(values, role):
    assert classify_field(field(**values)) == role


@pytest.mark.parametrize("values", [
    {"type": "password"},
    {"autocomplete": "cc-number"},
    {"autocomplete": "bday"},
    {"label": "Social Security Number"},
    {"name": "ssn"},
    {"label": "Date of Birth"},
    {"label": "Annual income"},
    {"label": "Driver's License"},
])
def test_sensitive_fields_are_never_mapped(values):
    assert classify_field(field(**values)) == "sensitive"
    assert plan_fill([field(**values)], SYNTHETIC_CONTACT).steps[0].action == "skip"


def test_autocomplete_beats_label():
    assert classify_field(field(autocomplete="email", label="Your Name")) == "email"


def test_label_beats_name_attribute():
    assert classify_field(field(label="Last Name", name="email")) == "last_name"


# --- Dropdowns and consent ---------------------------------------------------


@pytest.mark.parametrize(("info", "choice"), [
    (select("Preferred Contact Method", "Phone", "Email"), "Email"),
    (select("Purchase Timeframe", "This week", "This month", "Later"), "Later"),
    (select("When will you buy?", "Now", "Not sure"), "Not sure"),
    (select("Anything", "Red", "No preference"), "No preference"),
    (select("State", "Texas", "Ohio"), None),
    (select("Preferred Contact Method", "Phone", "Text"), None),
])
def test_neutral_dropdown_options(info, choice):
    assert neutral_option(info) == choice


def test_optional_dropdown_is_left_alone():
    step = plan_fill([select("Timeframe", "Later")], SYNTHETIC_CONTACT).steps[0]
    assert step.action == "skip"


@pytest.mark.parametrize("label", [
    "I agree to the terms", "I consent to be contacted", "Send me offers", "Tick here",
])
def test_required_checkboxes_are_reported_never_ticked(label):
    plan = plan_fill([field(type="checkbox", label=label, required=True)], SYNTHETIC_CONTACT)
    assert plan.consent_required == [label]
    assert plan.steps[0].action == "skip"
    assert plan.problems == []


def test_prechecked_marketing_box_is_unticked():
    info = field(type="checkbox", label="Subscribe to offers", checked=True)
    assert plan_fill([info], SYNTHETIC_CONTACT).steps[0].action == "uncheck"


@pytest.mark.parametrize(("info", "reason"), [
    (field(label="ZIP code", required=True), "unmapped_required_field"),
    (field(type="radio", label="Yes", required=True), "unmapped_required_field"),
    (field(label="SSN", required=True), "sensitive_required_field"),
    (select("State", "Ohio", required=True), "no_neutral_dropdown_option"),
])
def test_unfillable_required_fields_are_problems(info, reason):
    assert plan_fill([info], SYNTHETIC_CONTACT).problems[0][0] == reason


def test_summary_contains_no_contact_values():
    plan = plan_fill([field(label="Email"), field(label="Phone")], SYNTHETIC_CONTACT)
    assert SYNTHETIC_CONTACT.email not in str(plan.summary())
    assert SYNTHETIC_CONTACT.phone not in str(plan.summary())


# --- Form scoring ------------------------------------------------------------


def form(heading="Request Information", button="Send", fields=None, **values):
    default = [field(label="Name"), field(label="Email"), field(label="Phone"),
               field(tag="textarea")]
    data = {
        "fields": default if fields is None else fields, "headings": heading, "buttons": button,
        "identity": "", "destinations": ["http://h/send"], "search": False, "dialog": False,
    }
    return data | values


def test_inquiry_form_scores_well():
    score, excluded = score_form(form())
    assert excluded is None and score >= 7


@pytest.mark.parametrize(("data", "why"), [
    (form(heading="Join our newsletter"), "newsletter"),
    (form(button="Subscribe"), "newsletter"),
    (form(identity="mailing list"), "newsletter"),
    (form(heading="Sign In"), "login"),
    (form(heading="Apply for financing"), "finance"),
    (form(identity="creditApplication"), "finance"),
    (form(heading="Schedule Service"), "service"),
    (form(button="Book appointment"), "service"),
    (form(heading="Search inventory"), "search"),
    (form(search=True), "search"),
    (form(heading="Careers"), "careers"),
    (form(heading="Value your trade-in"), "trade_in"),
    (form(fields=[field(label="Email")]), "not_a_contact_form"),
    (form(fields=[field(label="Name"), field(tag="textarea")]), "not_a_contact_form"),
    (form(fields=[field(label="Email"), field(type="password")]), "login"),
])
def test_unrelated_forms_are_excluded(data, why):
    assert score_form(data) == (0, why)


def test_form_naming_the_vehicle_scores_higher():
    generic = score_form(form(), "2027 Acme Bolt")[0]
    specific = score_form(form(heading="Ask about the 2027 Acme Bolt"), "2027 Acme Bolt")[0]
    assert specific > generic


# --- Filling refuses without isolation ---------------------------------------


@pytest.mark.parametrize(("isolated", "sealed"), [(False, False), (True, False), (False, True)])
def test_fill_refuses_unless_network_is_cut(isolated, sealed):
    session = SimpleNamespace(isolated=isolated, guard=SimpleNamespace(sealed=sealed))
    with pytest.raises(Blocked, match="isolation_not_established"):
        fill_form(session, None, FillPlan())
