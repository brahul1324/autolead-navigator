"""Behaviour added after the first benchmark pass, and the limits on it."""

import fixture_forms as forms
import pytest
from fixture_sites import page, run_in_thread, serve

from autolead.config import Config
from autolead.discovery import MAX_RESULT_PAGES
from autolead.filling import classify_field
from autolead.models import Outcome
from autolead.runner import run
from autolead.safety import parse_origin
from autolead.vehicles import DETAIL_PATTERN, classify_listing

NAV = '<nav><a href="/stock">Inventory</a></nav>'
DETAILS = page("<h1>2027 Acme Bolt</h1><p>MSRP $30,000</p>")


def discover(url: str):
    host = frozenset({parse_origin(url).host_port})
    return run_in_thread(run, url, Config(authorized_hosts=host, content_wait_s=1.5))


def listing(block: str, link: str = "Details") -> dict:
    return {"block": block, "link": link, "heading": "", "alt": "", "href": ""}


# --- Listings without a price ------------------------------------------------


def test_vehicle_name_is_enough_on_a_new_inventory_page():
    assert classify_listing(listing("2027 Acme Bolt"), True, True) == "new"


@pytest.mark.parametrize(("block", "says_new", "is_inventory"), [
    ("2027 Acme Bolt", False, True),  # the page does not say "new"
    ("2027 Acme Bolt", True, False),  # "What's new", not a list of vehicles
    ("Join us for our 2027 summer picnic", True, True),  # a sentence, not a name
    ("Hours for 2027", True, True),
])
def test_a_year_alone_is_still_not_a_vehicle(block, says_new, is_inventory):
    assert classify_listing(listing(block), says_new, is_inventory) == "other"


def test_used_vehicle_without_a_price_is_still_used():
    assert classify_listing(listing("2027 Acme Bolt - Pre-Owned"), True, True) == "used"


@pytest.mark.parametrize("text", [
    "Send inquiry", "Enquire about this car", "12 miles", "Engine: 2.0L", "Stock # A1",
])
def test_more_ways_to_recognise_a_details_page(text):
    assert DETAIL_PATTERN.search(text)


def test_forename_is_a_first_name():
    field = {"label": "Forename", "aria": "", "name": "forename", "id": "", "placeholder": "",
             "autocomplete": "", "type": "", "tag": "input"}
    assert classify_field(field) == "first_name"


# --- Navigation --------------------------------------------------------------


def test_new_section_one_level_below_inventory():
    pages = {
        "/": page(NAV),
        "/stock": page('<h1>Our stock</h1><a href="/stock/fresh">New Vehicles</a>'
                       '<a href="/stock/old">Pre-Owned</a>'),
        "/stock/fresh": page('<h1>New Vehicles</h1><div><a href="/v/1">2027 Acme Bolt</a></div>'),
        "/v/1": DETAILS,
    }
    with serve(pages) as site:
        result = discover(site.url + "/")
    assert result.outcome == Outcome.VEHICLE_FOUND
    assert result.vehicle_url.endswith("/v/1")
    assert "GET /stock/old" not in site.requests


def results_page(number: int, content: str) -> tuple:
    return page(f'<h1>Inventory</h1>{content}<a href="/stock?p={number + 1}">Next page</a>')


USED_ROW = '<ul><li><a href="/u/{0}">2019 Acme Bolt - Used</a></li></ul>'
NEW_ROW = '<ul><li><a href="/v/1">2027 Acme Bolt - New</a></li></ul>'


def test_new_vehicle_on_the_second_page():
    pages = {
        "/": page(NAV), "/stock": results_page(1, USED_ROW.format(1)),
        "/stock?p=2": results_page(2, NEW_ROW), "/v/1": DETAILS,
    }
    with serve(pages) as site:
        result = discover(site.url + "/")
    assert result.outcome == Outcome.VEHICLE_FOUND


def test_endless_pages_are_not_followed_forever():
    pages = {"/": page(NAV), "/stock": results_page(1, USED_ROW.format(1))}
    for number in range(2, 20):
        pages[f"/stock?p={number}"] = results_page(number, USED_ROW.format(number))
    with serve(pages) as site:
        result = discover(site.url + "/")
    assert (result.outcome, result.reason) == (Outcome.NOT_FOUND, "no_new_vehicles")
    assert len([r for r in site.requests if r.startswith("GET /stock")]) == MAX_RESULT_PAGES


def test_next_page_on_another_origin_is_not_followed():
    with serve({"/": page("elsewhere")}) as other:
        pages = {
            "/": page(NAV),
            "/stock": page(f'<h1>Inventory</h1><a rel="next" href="{other.url}/">Next page</a>'),
        }
        with serve(pages) as site:
            assert discover(site.url + "/").outcome == Outcome.NOT_FOUND
    assert other.requests == []


def test_table_row_naming_the_year_twice():
    pages = {
        "/": page(NAV),
        "/stock": page('<h1>New vehicle stock</h1><table><tbody><tr><td>2027</td><td>Acme Bolt'
                       '</td><td>$30,000</td><td><a href="/v/1">2027 Acme Bolt details</a></td>'
                       "</tr></tbody></table>"),
        "/v/1": DETAILS,
    }
    with serve(pages) as site:
        assert discover(site.url + "/").outcome == Outcome.VEHICLE_FOUND


def test_details_page_drawn_late_by_script():
    late = page("""<div id="app"></div><script>setTimeout(() => {
        document.getElementById('app').innerHTML = '<h1>2027 Acme Bolt</h1><p>MSRP $30,000</p>';
    }, 700);</script>""")
    pages = {
        "/": page(NAV),
        "/stock": page('<h1>New cars</h1><div><a href="/v/1">2027 Acme Bolt</a> $30,000</div>'),
        "/v/1": late,
    }
    with serve(pages) as site:
        assert discover(site.url + "/").outcome == Outcome.VEHICLE_FOUND


def test_choice_is_the_same_every_time():
    pages = {
        "/": page(NAV),
        "/stock": page('<h1>New cars</h1><div><a href="/v/1">2027 Acme Bolt</a> $30,000</div>'
                       '<div><a href="/v/2">2027 Acme Dart</a> $31,000</div>'),
        "/v/1": DETAILS,
        "/v/2": page("<h1>2027 Acme Dart</h1><p>MSRP $31,000</p>"),
    }
    with serve(pages) as site:
        chosen = {discover(site.url + "/").vehicle_url for _ in range(3)}
    assert chosen == {site.url + "/v/1"}


def test_bare_vehicle_name_page_can_be_submitted_to():
    """The pieces together: no price anywhere in the list, then a normal submission."""
    sent = page("<h2>Thank you, your inquiry has been received.</h2>")
    pages = forms.dealership(forms.simple_form(), {"/send": sent})
    with serve(pages) as site:
        url = site.url + "/"
        host = frozenset({parse_origin(url).host_port})
        config = Config(authorized_hosts=host, authorized_submit_hosts=host, submit_local=True,
                        content_wait_s=1.5, confirm_wait_s=2.0)
        result = run_in_thread(run, url, config)
    assert result.outcome == Outcome.CONFIRMED
    assert site.posts == ["POST /send"]
