"""Browser checks of the simulator's dynamic behaviour, using headless Chromium.

The steps are scripted by hand for each page. This is not the production automation.
"""

from urllib.parse import urlsplit

import pytest
from helpers import valid_data
from playwright.sync_api import expect

from simulator import HOST
from simulator.scenarios import NEW_VEHICLES, SCENARIOS

VEHICLE = NEW_VEHICLES[0]


@pytest.fixture(autouse=True)
def loopback_only(page):
    """Abort any browser request that would leave this computer."""
    blocked = []

    def guard(route):
        if urlsplit(route.request.url).hostname == HOST:
            route.continue_()
        else:
            blocked.append(route.request.url)
            route.abort()

    page.route("**/*", guard)
    yield
    assert blocked == []


def fill(target, scenario):
    """Fill the inquiry form. `target` is a page or a frame."""
    data = valid_data(scenario)
    for field in scenario.fields:
        box = target.locator(f'form.inquiry [name="{field.name}"]')
        if field.kind == "select":
            box.select_option(data[field.name])
        elif field.kind == "consent":
            box.check()
        else:
            box.fill(data[field.name])


def send(target):
    target.get_by_role("button", name="Send Inquiry").click()


def expect_confirmation(target, leads):
    expect(target.get_by_text("your inquiry has been received")).to_be_visible()
    assert len(leads) == 1
    expect(target.locator("#reference")).to_have_text(leads[0]["reference"])


def open_vehicle(page, live_url, scenario):
    page.goto(f"{live_url}/d/{scenario.id}/{scenario.detail_slug}/{VEHICLE.id}")


def test_standard_journey_from_homepage(page, live_url, leads):
    s = SCENARIOS["standard"]
    page.goto(f"{live_url}/d/{s.id}/")
    page.get_by_role("link", name=s.nav_label).click()
    page.get_by_role("link", name=VEHICLE.name).click()
    fill(page, s)
    send(page)
    expect_confirmation(page, leads)


def test_dropdown_link_is_hidden_until_menu_opens(page, live_url):
    s = SCENARIOS["dropdown"]
    page.goto(f"{live_url}/d/{s.id}/")
    link = page.get_by_role("link", name=s.nav_label)
    expect(link).to_be_hidden()
    page.get_by_role("button", name="Shop").click()
    link.click()
    expect(page.get_by_role("link", name=VEHICLE.name)).to_be_visible()


def test_javascript_inventory_appears_after_loading(page, live_url):
    s = SCENARIOS["js-inventory"]
    page.goto(f"{live_url}/d/{s.id}/{s.inventory_slug}")
    page.get_by_role("link", name=VEHICLE.name).click()
    expect(page.get_by_role("heading", name=VEHICLE.name, exact=True)).to_be_visible()


def test_modal_form_opens_and_submits(page, live_url, leads):
    s = SCENARIOS["modal"]
    open_vehicle(page, live_url, s)
    expect(page.locator("form.inquiry")).to_be_hidden()
    page.get_by_role("button", name="Check Availability").click()
    fill(page, s)
    send(page)
    expect_confirmation(page, leads)


def test_iframe_form_submits_inside_the_frame(page, live_url, leads):
    s = SCENARIOS["iframe"]
    open_vehicle(page, live_url, s)
    expect(page.locator("form.inquiry")).to_have_count(0)  # not in the outer page
    frame = page.frame_locator('iframe[title="Vehicle inquiry"]')
    fill(frame, s)
    send(frame)
    expect_confirmation(frame, leads)


def test_required_dropdown_stops_incomplete_submission(page, live_url, leads):
    s = SCENARIOS["required-fields"]
    open_vehicle(page, live_url, s)
    fill(page, s)
    page.locator('[name="timeframe"]').select_option("")
    send(page)
    assert page.locator('[name="timeframe"]').evaluate("e => e.validity.valueMissing")
    assert leads == []

    page.locator('[name="timeframe"]').select_option("This month")
    send(page)
    expect_confirmation(page, leads)


def test_slow_page_still_completes(page, live_url, leads):
    s = SCENARIOS["slow"]
    open_vehicle(page, live_url, s)
    fill(page, s)
    send(page)
    expect_confirmation(page, leads)


def test_validation_error_is_visible(page, live_url, leads):
    s = SCENARIOS["validation-error"]
    open_vehicle(page, live_url, s)
    fill(page, s)
    send(page)
    expect(page.get_by_role("alert")).to_contain_text("could not accept your request")
    assert leads == []


def test_captcha_is_shown_and_blocks(page, live_url, leads):
    s = SCENARIOS["captcha"]
    open_vehicle(page, live_url, s)
    expect(page.locator("[data-simulated-captcha]")).to_be_visible()
    fill(page, s)
    send(page)
    expect(page.get_by_role("alert")).to_contain_text("CAPTCHA verification required")
    assert leads == []
