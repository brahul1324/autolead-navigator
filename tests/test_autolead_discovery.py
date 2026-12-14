"""Integration tests: the production tool driving real headless Chromium.

All sites are local. Discovery stops at the vehicle page; nothing is filled in
or submitted, so these are not inquiry successes.
"""

import json
from pathlib import Path

import fixture_sites as sites
import pytest
from fixture_sites import page, redirect, run_in_thread, serve
from flask import request

from autolead.browser import open_browser
from autolead.cli import main
from autolead.config import Config
from autolead.models import Outcome
from autolead.runner import run
from autolead.safety import parse_origin
from simulator.scenarios import NEW_VEHICLES, SCENARIOS


def config_for(*host_ports, **overrides) -> Config:
    settings = {"content_wait_s": 2.0, "step_timeout_s": 10.0} | overrides
    return Config(authorized_hosts=frozenset(host_ports), **settings)


def discover(url: str, **overrides):
    return run_in_thread(run, url, config_for(parse_origin(url).host_port, **overrides))


def discover_site(pages: dict, **overrides):
    with serve(pages) as site:
        return discover(site.url + "/", **overrides), site


# --- Against the simulator ---------------------------------------------------

EXPECTED = {
    "standard": (Outcome.VEHICLE_FOUND, "details_page_verified"),
    "dropdown": (Outcome.VEHICLE_FOUND, "details_page_verified"),
    "js-inventory": (Outcome.VEHICLE_FOUND, "details_page_verified"),
    "layout-table": (Outcome.VEHICLE_FOUND, "details_page_verified"),
    "layout-list": (Outcome.VEHICLE_FOUND, "details_page_verified"),
    "modal": (Outcome.VEHICLE_FOUND, "details_page_verified"),
    "iframe": (Outcome.VEHICLE_FOUND, "details_page_verified"),
    "required-fields": (Outcome.VEHICLE_FOUND, "details_page_verified"),
    "slow": (Outcome.VEHICLE_FOUND, "details_page_verified"),
    # These three differ only at submission time, which is not attempted.
    "validation-error": (Outcome.VEHICLE_FOUND, "details_page_verified"),
    "server-error": (Outcome.VEHICLE_FOUND, "details_page_verified"),
    "unconfirmed": (Outcome.VEHICLE_FOUND, "details_page_verified"),
    "no-inventory": (Outcome.NOT_FOUND, "no_inventory_link"),
    "empty-inventory": (Outcome.NOT_FOUND, "empty_inventory"),
    "captcha": (Outcome.BLOCKED, "captcha"),
}


def test_every_simulator_scenario_has_an_expectation():
    assert EXPECTED.keys() == SCENARIOS.keys()


@pytest.fixture
def server_log(app):
    """Record every request the simulator receives."""
    log = []
    app.before_request(lambda: log.append((request.method, request.path)))
    return log


@pytest.mark.parametrize("scenario_id", EXPECTED)
def test_simulator_scenario(server_log, live_url, leads, scenario_id):
    scenario = SCENARIOS[scenario_id]
    result = discover(f"{live_url}/d/{scenario_id}/")

    assert (result.outcome, result.reason) == EXPECTED[scenario_id], result
    if result.outcome == Outcome.VEHICLE_FOUND:
        assert result.inventory_url.endswith(f"/{scenario.inventory_slug}")
        assert result.vehicle_url.endswith(f"/{scenario.detail_slug}/{NEW_VEHICLES[0].id}")
        assert result.vehicle_title == NEW_VEHICLES[0].name

    # Read-only: nothing sent, no test-only pages, no used inventory.
    assert leads == []
    assert all(method in ("GET", "HEAD") for method, _ in server_log)
    assert not any(path.startswith("/_sim") for _, path in server_log)
    assert not any(path.endswith("/used") for _, path in server_log)
    assert result.blocked_requests == []


def test_two_second_page_delay_is_tolerated(app, live_url):
    app.config["SLOW_DELAY_SECONDS"] = 2.0
    assert discover(f"{live_url}/d/slow/").outcome == Outcome.VEHICLE_FOUND


# --- Unfamiliar layouts ------------------------------------------------------


def test_unfamiliar_javascript_menu_and_tiles():
    result, site = discover_site(sites.TILES)
    assert result.outcome == Outcome.VEHICLE_FOUND, result
    assert result.inventory_url == f"{site.url}/lot/fresh"
    assert result.vehicle_url == f"{site.url}/lot/unit?id=2"  # id=1 is certified used
    assert "GET /lot/unit?id=1" not in site.requests
    assert "GET /lot/approved" not in site.requests


def test_unfamiliar_icon_link_redirect_and_sections():
    result, site = discover_site(sites.SECTIONS)
    assert result.outcome == Outcome.VEHICLE_FOUND, result
    assert result.inventory_url == f"{site.url}/catalogue/index"  # after the redirect
    assert result.vehicle_url == f"{site.url}/catalogue/meridian"
    assert result.vehicle_title == "2027 Tavo Meridian"
    assert "GET /catalogue/ridge" not in site.requests  # used: has mileage


def test_misleading_links_and_mismatched_details_page():
    result, site = discover_site(sites.MISLEADING)
    assert result.outcome == Outcome.VEHICLE_FOUND, result
    assert result.inventory_url == f"{site.url}/showroom"
    assert result.vehicle_url == f"{site.url}/car/right"
    assert "GET /car/old" not in site.requests


def test_only_used_vehicles_is_not_found():
    result, _ = discover_site({
        "/": page('<a href="/new">New Vehicles</a>'),
        "/new": page('<h1>Vehicles</h1><article><a href="/v">2019 Acme Bolt</a>'
                     "<p>Used, $9,000</p></article>"),
    })
    assert (result.outcome, result.reason) == (Outcome.NOT_FOUND, "no_new_vehicles")
    assert result.vehicle_url is None


def test_details_page_that_never_matches_is_not_found():
    result, _ = discover_site({
        "/": page('<a href="/new">New Vehicles</a>'),
        "/new": page('<article><a href="/v">2027 Acme Bolt</a><p>New $1</p></article>'),
        "/v": page("<h1>Contact us</h1>"),
    })
    assert (result.outcome, result.reason) == (Outcome.NOT_FOUND, "vehicle_details_not_verified")


# --- Navigation boundaries ---------------------------------------------------


def test_external_links_and_resources_are_not_reached():
    result, _ = discover_site({
        "/": page('<a href="http://dealer.example/new">New Inventory</a>'
                  '<img src="http://tracker.example/pixel.png">'),
    })
    assert (result.outcome, result.reason) == (Outcome.NOT_FOUND, "no_inventory_link")
    assert result.blocked_requests == ["GET http://tracker.example/pixel.png"]


def test_other_local_port_receives_nothing():
    with serve({"/": page("secret")}) as other:
        result, _ = discover_site({
            "/": page(f'<a href="{other.url}/">New Inventory</a>'
                      f'<script>fetch("{other.url}/leak")</script>'),
        })
        assert result.outcome == Outcome.NOT_FOUND
        assert other.requests == []


@pytest.mark.parametrize("target", ["external", "other_port"])
def test_redirect_to_another_origin_is_blocked(target):
    with serve({"/": page("elsewhere")}) as other:
        destination = "http://dealer.example/" if target == "external" else other.url + "/"
        result, _ = discover_site({"/": redirect(destination)})
        assert (result.outcome, result.reason) == (
            Outcome.BLOCKED, "redirect_to_unexpected_origin")
        assert other.requests == []


def test_redirect_chain_cannot_escape_on_a_later_hop():
    with serve({"/": page("elsewhere")}) as other:
        result, _ = discover_site({"/": redirect("/a"), "/a": redirect(other.url + "/")})
        assert result.reason == "redirect_to_unexpected_origin"
        assert other.requests == []


def test_script_redirect_to_another_origin_is_not_followed():
    with serve({"/": page("elsewhere")}) as other:
        result, _ = discover_site({
            "/": page(f'<script>location.href = "{other.url}/"</script>')})
        assert result.outcome != Outcome.VEHICLE_FOUND
        assert other.requests == []


def test_redirected_subresource_cannot_leave_the_origin():
    with serve({"/x": page("x")}) as other:
        discover_site({
            "/": page('<img src="/img">'),
            "/img": redirect(other.url + "/x"),
        })
        assert other.requests == []


def test_page_scripts_cannot_send_data():
    result, site = discover_site({
        "/": page('<form method="post" action="/collect"><input name="a" value="1"></form>'
                  '<script>fetch("/beacon", {method: "POST", body: "x"})</script>'),
    })
    assert not any(r.startswith("POST") for r in site.requests)
    assert any(b.startswith("POST") for b in result.blocked_requests)


# --- Blocking conditions -----------------------------------------------------


@pytest.mark.parametrize(("response", "reason"), [
    ((403, {}, "Forbidden"), "http_403"),
    ((429, {}, "Slow down"), "http_429"),
    (page("<h1>Please verify you are human</h1>"), "captcha"),
    (page('<div class="g-recaptcha" data-sitekey="x"></div>'), "captcha"),
    (page("<h1>Access Denied</h1>"), "access_denied"),
    (page("", title="Checking your browser"), "access_denied"),
])
def test_blocking_pages_stop_the_run(response, reason):
    result, site = discover_site({"/": response, "/new": page("never")})
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, reason)
    assert site.requests.count("GET /") == 1  # no retry


def test_block_on_inventory_page_stops_without_trying_other_links():
    result, site = discover_site({
        "/": page('<a href="/new">New Vehicles</a><a href="/showroom">Showroom</a>'),
        "/new": (403, {}, "Forbidden"),
    })
    assert result.outcome == Outcome.BLOCKED
    assert "GET /showroom" not in site.requests


# --- Timeouts and errors -----------------------------------------------------


def test_page_that_is_too_slow_times_out():
    result, _ = discover_site({"/": sites.delayed(4, page("late"))}, step_timeout_s=1.0)
    assert (result.outcome, result.reason) == (Outcome.ERROR, "page_timeout")
    assert result.duration_s < 10


def test_whole_run_has_a_time_limit():
    result, _ = discover_site({"/": page("hi")}, run_timeout_s=0.0)
    assert (result.outcome, result.reason) == (Outcome.ERROR, "run_timeout")


def test_unreachable_site_is_an_error():
    with serve({}) as site:
        url = site.url + "/"
    result = discover(url)  # the server has stopped
    assert result.outcome == Outcome.ERROR


def test_missing_homepage_is_not_found():
    result, _ = discover_site({})
    assert (result.outcome, result.reason) == (Outcome.NOT_FOUND, "homepage_http_404")


def test_redirect_loop_is_an_error():
    result, _ = discover_site({"/": redirect("/")})
    assert (result.outcome, result.reason) == (Outcome.ERROR, "too_many_redirects")


# --- Browser lifecycle -------------------------------------------------------


@pytest.mark.parametrize("fail", [False, True], ids=["normal_exit", "after_exception"])
def test_browser_is_always_closed(fail):
    def use_browser():
        browsers = []
        try:
            with open_browser(config_for(), parse_origin("http://127.0.0.1:1/")) as session:
                browsers.append(session.browser)
                assert session.browser.is_connected()
                if fail:
                    raise RuntimeError("boom")
        except RuntimeError:
            pass
        return browsers[0].is_connected()

    assert run_in_thread(use_browser) is False


# --- Command line ------------------------------------------------------------


def test_cli_prints_result_and_exit_code(live_url, capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # ignore any local .env
    monkeypatch.delenv("AUTHORIZED_HOSTS", raising=False)
    host_port = live_url.removeprefix("http://")
    code = run_in_thread(main, [f"{live_url}/d/standard/", "--authorize", host_port])
    output = json.loads(capsys.readouterr().out)
    assert code == 0
    assert output["outcome"] == "VEHICLE_FOUND"


def test_cli_without_authorization_is_blocked(capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AUTHORIZED_HOSTS", raising=False)
    assert main(["http://127.0.0.1:5055/"]) == 3
    assert json.loads(capsys.readouterr().out)["reason"] == "unauthorized_host"


# --- Independence from the simulator -----------------------------------------


def test_production_code_knows_nothing_about_the_simulator():
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (Path(__file__).parent.parent / "autolead").glob("*.py")
    )
    forbidden = ["import simulator", "from simulator", "_sim", "/d/", "data-simulated",
                 *(s.dealer for s in SCENARIOS.values()),
                 *(v.id for v in NEW_VEHICLES)]
    assert [word for word in forbidden if word in source] == []
