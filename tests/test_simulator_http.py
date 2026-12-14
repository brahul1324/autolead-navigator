"""Simulator tests that do not need a browser.

These check the test simulator itself. They say nothing about real dealership websites.
"""

import re
import time
from pathlib import Path

import pytest
from helpers import valid_data

from simulator import HOST
from simulator.app import is_reserved_email
from simulator.scenarios import NEW_VEHICLES, SCENARIOS

ALL = list(SCENARIOS.values())
POSITIVE = [s for s in ALL if s.positive]
VEHICLE = NEW_VEHICLES[0]


def ids(scenario):
    return scenario.id


def inventory_path(s):
    return f"/d/{s.id}/{s.inventory_slug}"


def detail_path(s):
    return f"/d/{s.id}/{s.detail_slug}/{VEHICLE.id}"


def submit_path(s):
    return f"/d/{s.id}/inquiry/{VEHICLE.id}"


def form_html(client, s):
    if s.form_mode == "iframe":
        return client.get(f"/d/{s.id}/inquiry-frame/{VEHICLE.id}").get_data(as_text=True)
    return client.get(detail_path(s)).get_data(as_text=True)


# --- Routes -----------------------------------------------------------------

def test_index_lists_every_scenario(client):
    page = client.get("/").get_data(as_text=True)
    for s in ALL:
        assert f'href="/d/{s.id}/"' in page


@pytest.mark.parametrize("s", ALL, ids=ids)
def test_homepage_and_side_pages_respond(client, s):
    for path in (f"/d/{s.id}/", f"/d/{s.id}/used", f"/d/{s.id}/service"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "SIMULATED SITE" in response.get_data(as_text=True)


@pytest.mark.parametrize("path", [
    "/d/unknown/",
    "/d/standard/wrong-slug",
    "/d/standard/vehicle/unknown-car",
    "/d/standard/wrong/aurelia-solstice",
    "/d/standard/inquiry-frame/aurelia-solstice",
    "/d/standard/api/vehicles",
    "/d/standard/confirmation/SIM-00000000",
])
def test_unknown_routes_return_404(client, path):
    assert client.get(path).status_code == 404


# --- Positive scenarios -----------------------------------------------------

@pytest.mark.parametrize("s", POSITIVE, ids=ids)
def test_homepage_links_to_new_inventory(client, s):
    page = client.get(f"/d/{s.id}/").get_data(as_text=True)
    assert f'href="{inventory_path(s)}"' in page
    assert s.nav_label in page


@pytest.mark.parametrize("s", POSITIVE, ids=ids)
def test_inventory_lists_vehicles_with_detail_pages(client, s):
    page = client.get(inventory_path(s)).get_data(as_text=True)
    if s.layout == "js":
        assert VEHICLE.name not in page  # only appears after JavaScript runs
        urls = [v["url"] for v in client.get(f"/d/{s.id}/api/vehicles").get_json()]
    else:
        urls = re.findall(rf'href="(/d/{s.id}/{s.detail_slug}/[^"]+)"', page)
    assert len(urls) == len(NEW_VEHICLES)
    for url in urls:
        assert client.get(url).status_code == 200, url


@pytest.mark.parametrize("s", POSITIVE, ids=ids)
def test_inquiry_form_has_expected_fields(client, s):
    page = form_html(client, s)
    assert f'action="{submit_path(s)}"' in page
    for field in s.fields:
        assert f'name="{field.name}"' in page


@pytest.mark.parametrize("s", POSITIVE, ids=ids)
def test_valid_submission_is_recorded_and_confirmed(client, leads, s):
    response = client.post(submit_path(s), data=valid_data(s))
    assert response.status_code == 303
    assert len(leads) == 1
    reference = leads[0]["reference"]
    assert leads[0]["scenario"] == s.id
    assert response.headers["Location"].endswith(f"/confirmation/{reference}")

    confirmation = client.get(response.headers["Location"])
    text = confirmation.get_data(as_text=True)
    assert confirmation.status_code == 200
    assert "your inquiry has been received" in text
    assert reference in text


def test_confirmation_cannot_be_viewed_from_another_dealership(client, leads):
    client.post(submit_path(SCENARIOS["standard"]), data=valid_data(SCENARIOS["standard"]))
    reference = leads[0]["reference"]
    assert client.get(f"/d/modal/confirmation/{reference}").status_code == 404


# --- Invalid input ----------------------------------------------------------

@pytest.mark.parametrize("s", POSITIVE, ids=ids)
def test_each_missing_field_is_rejected(client, leads, s):
    for field in s.fields:
        data = valid_data(s)
        del data[field.name]
        response = client.post(submit_path(s), data=data)
        assert response.status_code == 422, field.name
        assert 'role="alert"' in response.get_data(as_text=True)
    assert leads == []


@pytest.mark.parametrize(("scenario_id", "name", "value"), [
    ("standard", "email", "not-an-email"),
    ("standard", "email", "someone@real-domain.com"),
    ("standard", "phone", "123"),
    ("standard", "first_name", "   "),
    ("required-fields", "timeframe", "Never"),
])
def test_bad_values_are_rejected(client, leads, scenario_id, name, value):
    s = SCENARIOS[scenario_id]
    response = client.post(submit_path(s), data=valid_data(s) | {name: value})
    assert response.status_code == 422
    assert leads == []


@pytest.mark.parametrize(("email", "allowed"), [
    ("a@example.com", True),
    ("a@dealer.test", True),
    ("a@sample.example", True),
    ("a@example.com.evil.com", False),
    ("a@notexample.com", False),
    ("a b@example.com", False),
])
def test_only_reserved_email_domains_are_allowed(email, allowed):
    assert is_reserved_email(email) is allowed


# --- Negative scenarios -----------------------------------------------------

def test_validation_error_rejects_even_valid_data(client, leads):
    s = SCENARIOS["validation-error"]
    response = client.post(submit_path(s), data=valid_data(s))
    assert response.status_code == 422
    assert "could not accept your request" in response.get_data(as_text=True)
    assert leads == []


def test_server_error_returns_500_without_confirmation(client, leads):
    s = SCENARIOS["server-error"]
    response = client.post(submit_path(s), data=valid_data(s))
    assert response.status_code == 500
    assert "Confirmation number" not in response.get_data(as_text=True)
    assert leads == []


def test_unconfirmed_saves_lead_but_shows_no_confirmation(client, leads):
    s = SCENARIOS["unconfirmed"]
    response = client.post(submit_path(s), data=valid_data(s))
    text = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "being processed" in text
    assert "Confirmation number" not in text
    assert len(leads) == 1


def test_no_inventory_has_no_new_vehicle_link(client):
    s = SCENARIOS["no-inventory"]
    assert inventory_path(s) not in client.get(f"/d/{s.id}/").get_data(as_text=True)
    assert client.get(inventory_path(s)).status_code == 404
    assert client.get(detail_path(s)).status_code == 404


def test_empty_inventory_lists_nothing(client):
    s = SCENARIOS["empty-inventory"]
    response = client.get(inventory_path(s))
    assert response.status_code == 200
    assert "No new vehicles" in response.get_data(as_text=True)
    assert client.get(detail_path(s)).status_code == 404


def test_captcha_blocks_submission(client, leads):
    s = SCENARIOS["captcha"]
    assert "data-simulated-captcha" in form_html(client, s)
    response = client.post(submit_path(s), data=valid_data(s))
    assert response.status_code == 403
    assert leads == []


def test_slow_scenario_is_delayed(client, app):
    start = time.perf_counter()
    assert client.get("/d/slow/").status_code == 200
    assert time.perf_counter() - start >= app.config["SLOW_DELAY_SECONDS"] * 0.9


# --- Isolation --------------------------------------------------------------

def test_newsletter_decoy_does_not_create_a_lead(client, leads):
    response = client.post("/d/standard/newsletter",
                           data={"newsletter_email": "test.inquiry@example.com"})
    assert response.status_code == 200
    assert leads == []


def test_simulator_uses_loopback_only():
    assert HOST == "127.0.0.1"


def test_foreign_host_header_is_refused(client):
    assert client.get("/", headers={"Host": "attacker.example"}).status_code == 400


def test_templates_reference_no_external_addresses():
    templates = Path(__file__).parent.parent / "simulator" / "templates"
    for template in templates.glob("*.html"):
        assert not re.search(r"https?://", template.read_text(encoding="utf-8")), template.name
