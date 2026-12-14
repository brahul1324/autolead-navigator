"""Unit tests for the production tool. No browser is started."""

import pytest

from autolead import runner
from autolead.config import Config, load_config
from autolead.discovery import EMPTY_PATTERN, score_link
from autolead.models import Blocked, Outcome
from autolead.safety import Origin, authorize_target, parse_origin, redact_url, same_origin
from autolead.vehicles import classify_listing, vehicle_title

# --- URL validation ----------------------------------------------------------


@pytest.mark.parametrize(("url", "reason"), [
    ("file:///C:/Windows/win.ini", "unsupported_scheme"),
    ("ftp://127.0.0.1/", "unsupported_scheme"),
    ("javascript:alert(1)", "unsupported_scheme"),
    ("data:text/html,hi", "unsupported_scheme"),
    ("127.0.0.1:5055", "unsupported_scheme"),
    ("http://user:pass@127.0.0.1/", "embedded_credentials"),
    ("http://user@127.0.0.1/", "embedded_credentials"),
    ("http://", "invalid_url"),
    ("http://127.0.0.1:99999/", "invalid_url"),
    ("http://127.0.0.1 /", "invalid_url"),
    ("http://127.0.0.1\\@evil.example/", "invalid_url"),
])
def test_unsafe_urls_are_rejected(url, reason):
    with pytest.raises(Blocked) as error:
        parse_origin(url)
    assert error.value.reason == reason


def test_origin_includes_default_port():
    assert parse_origin("HTTP://LocalHost/path") == Origin("http", "localhost", 80)


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:5001/",  # other port
    "https://127.0.0.1:5000/",  # other scheme
    "http://localhost:5000/",  # other host name
    "http://127.0.0.1.evil.example:5000/",
])
def test_different_origins_do_not_match(url):
    assert not same_origin(url, Origin("http", "127.0.0.1", 5000))


# --- Authorization -----------------------------------------------------------


def test_nothing_is_authorized_by_default():
    with pytest.raises(Blocked, match="unauthorized_host"):
        authorize_target("http://127.0.0.1:5055/", Config())


def test_authorization_is_for_one_exact_port():
    config = Config(authorized_hosts=frozenset({"127.0.0.1:5055"}))
    assert authorize_target("http://127.0.0.1:5055/", config).port == 5055
    with pytest.raises(Blocked, match="unauthorized_host"):
        authorize_target("http://127.0.0.1:5056/", config)


@pytest.mark.parametrize("url", [
    "http://dealer.example/", "http://192.168.1.10/", "http://127.0.0.1.evil.example/",
])
def test_external_hosts_are_refused_even_if_listed(url):
    host = parse_origin(url).host_port
    with pytest.raises(Blocked, match="external_host_not_allowed"):
        authorize_target(url, Config(authorized_hosts=frozenset({host})))


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:5055/",
    "http://dealer.example/",
    "file:///etc/passwd",
])
def test_refused_urls_never_open_a_browser(monkeypatch, url):
    monkeypatch.setattr(runner, "open_browser", lambda *a: pytest.fail("browser opened"))
    assert runner.run(url, Config()).outcome == Outcome.BLOCKED


def test_credentials_are_not_echoed_in_results():
    result = runner.run("http://admin:hunter2@127.0.0.1:5055/", Config())
    assert result.reason == "embedded_credentials"
    assert "hunter2" not in str(result.to_dict())
    assert redact_url("http://a:b@host/x") == "http://***@host/x"


# --- Configuration -----------------------------------------------------------


def test_config_reads_env_file_and_command_line(tmp_path):
    env = tmp_path / ".env"
    env.write_text('# comment\nAUTHORIZED_HOSTS="127.0.0.1:1, localhost:2"\n', encoding="utf-8")
    config = load_config(env, extra_hosts=["127.0.0.1:3"], environ={})
    assert config.authorized_hosts == {"127.0.0.1:1", "localhost:2", "127.0.0.1:3"}


def test_submit_list_does_not_grant_access(tmp_path):
    config = load_config(tmp_path / "none", environ={"AUTHORIZED_SUBMIT_HOSTS": "127.0.0.1:1"})
    assert config.authorized_hosts == frozenset()


# --- Link scoring ------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "New Vehicles", "New Inventory", "Shop New", "Browse New Cars", "New Models",
    "Showroom", "View Inventory",
])
def test_inventory_wording_scores_high(text):
    assert score_link(text, "http://h/x") >= 3


@pytest.mark.parametrize("text", [
    "Used Vehicles", "Pre-Owned Inventory", "Certified Cars", "New & Used Cars",
])
def test_used_links_are_never_followed(text):
    assert score_link(text, "http://h/x") is None


@pytest.mark.parametrize("text", [
    "Service", "Latest News", "Newsletter", "New Service Specials", "Home", "About Us",
])
def test_unrelated_links_score_low(text):
    assert score_link(text, "http://h/x") < 3


def test_used_word_in_address_excludes_link():
    assert score_link("Vehicles", "http://h/used-cars") is None


# --- Vehicle classification --------------------------------------------------


def listing(block, link="Details", heading="", alt=""):
    return {"block": block, "link": link, "heading": heading, "alt": alt, "href": ""}


@pytest.mark.parametrize(("block", "page_says_new", "kind"), [
    ("2027 Acme Bolt\nNew - $30,000", False, "new"),
    ("2027 Acme Bolt\nMSRP $30,000", False, "new"),
    ("2027 Acme Bolt\n$30,000", True, "new"),
    ("2027 Acme Bolt\n$30,000", False, "other"),
    ("2021 Acme Bolt\nUsed $15,000", True, "used"),
    ("2023 Acme Bolt\nCertified $25,000", True, "used"),
    ("2022 Acme Bolt\nPre-Owned", True, "used"),
    ("2020 Acme Bolt\n38,200 miles $14,000", True, "used"),
    ("Our 2027 plans", True, "other"),
    ("Floor mats\nNew $30", True, "other"),
])
def test_listing_classification(block, page_says_new, kind):
    assert classify_listing(listing(block), page_says_new) == kind


def test_title_comes_from_line_with_model_year():
    assert vehicle_title(listing("Brand new\n2027 Acme Bolt\n$1")) == "2027 Acme Bolt"


@pytest.mark.parametrize("text", [
    "No new vehicles are currently available.",
    "No vehicles found",
    "0 new vehicles",
    "No results match your search",
])
def test_empty_inventory_messages(text):
    assert EMPTY_PATTERN.search(text)
