"""The external-execution policy (scope.py). Pure checks: nothing here opens a browser
or touches a network. External access is OFF; these tests show the policy is right
for the day it is switched on, and that it stays off until then.
"""

import json
from pathlib import Path

import pytest

from autolead import runner, scope
from autolead.config import Config, load_config
from autolead.contact import contact_problems
from autolead.models import SYNTHETIC_CONTACT, Blocked
from autolead.safety import authorize_submission, authorize_target, connection_target, parse_origin

SITE = {"host": "dealer.example.com", "browse": True, "fill": True, "submit": True,
        "form_hosts": ["leads.provider.example.net"], "approved_by": "A. Owner",
        "approved_on": "2026-12-12"}


def scope_with(**changes):
    return scope.parse_scope({"version": 1, "sites": [{**SITE, **changes}]})


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(scope, "EXTERNAL_ACCESS_ENABLED", True)


# --- the switch is off ---------------------------------------------------------------


def test_external_access_is_off_in_this_version():
    assert scope.EXTERNAL_ACCESS_ENABLED is False


@pytest.mark.parametrize("permission", ["browse", "fill", "submit"])
def test_nothing_external_is_allowed_while_the_switch_is_off(permission):
    with pytest.raises(Blocked, match="external_access_disabled"):
        scope.check_external("https://dealer.example.com/", scope_with(), permission)


def test_target_without_a_scope_is_refused_as_before():
    with pytest.raises(Blocked, match="external_host_not_allowed"):
        authorize_target("https://dealer.example.com/", Config())


def test_scope_does_not_open_external_access_through_the_runner():
    config = Config(scope=scope_with())
    with pytest.raises(Blocked, match="external_access_disabled"):
        runner.check_request("https://dealer.example.com/", config)


def test_connection_layer_still_reaches_this_computer_only(enabled):
    origin = parse_origin("https://dealer.example.com/")
    assert scope.check_external("https://dealer.example.com/", scope_with(), "browse") == origin
    with pytest.raises(Blocked, match="unexpected_origin"):  # the second lock
        connection_target("https://dealer.example.com/", origin)


def test_local_addresses_are_not_affected_by_a_scope():
    config = Config(authorized_hosts=frozenset({"127.0.0.1:5055"}), scope=scope_with())
    assert authorize_target("http://127.0.0.1:5055/", config).host == "127.0.0.1"


# --- the policy, as it will apply ----------------------------------------------------


def test_listed_site_passes_each_permission(enabled):
    for permission in scope.PERMISSIONS:
        assert scope.check_external(
            "https://dealer.example.com/new", scope_with(), permission).host == "dealer.example.com"


@pytest.mark.parametrize(("url", "reason"), [
    ("http://dealer.example.com/", "https_required"),
    ("https://dealer.example.com:8443/", "port_not_authorized"),
    ("https://other.example.com/", "host_not_in_scope"),
    ("https://www.dealer.example.com/", "host_not_in_scope"),  # exact names only
    ("https://dealer.example.com.evil.test/", "host_not_in_scope"),
    ("https://user:pw@dealer.example.com/", "embedded_credentials"),
    ("https://127.0.0.1/", "host_not_in_scope"),
    ("ftp://dealer.example.com/", "unsupported_scheme"),
])
def test_urls_outside_the_scope_are_refused(enabled, url, reason):
    with pytest.raises(Blocked, match=reason):
        scope.check_external(url, scope_with(), "browse")


@pytest.mark.parametrize(("flags", "allowed", "refused"), [
    ({"browse": True, "fill": False, "submit": False}, ["browse"], ["fill", "submit"]),
    ({"browse": True, "fill": True, "submit": False}, ["browse", "fill"], ["submit"]),
    ({"browse": False, "fill": False, "submit": False}, [], ["browse", "fill", "submit"]),
])
def test_permissions_are_separate(enabled, flags, allowed, refused):
    scope_file = scope_with(**flags)
    for permission in allowed:
        scope.check_external("https://dealer.example.com/", scope_file, permission)
    for permission in refused:
        with pytest.raises(Blocked, match=f"{permission}_not_permitted"):
            scope.check_external("https://dealer.example.com/", scope_file, permission)


def test_submission_to_external_host_needs_submit_permission(enabled):
    origin = parse_origin("https://dealer.example.com/")
    authorize_submission(origin, Config(scope=scope_with()))
    with pytest.raises(Blocked, match="submit_not_permitted"):
        authorize_submission(origin, Config(scope=scope_with(submit=False)))
    with pytest.raises(Blocked, match="submission_not_authorized"):
        authorize_submission(origin, Config())


def test_form_provider_needs_a_listing_of_its_own(enabled):
    # Being named as a form host of a dealership permits nothing by itself.
    with pytest.raises(Blocked, match="host_not_in_scope"):
        scope.check_external("https://leads.provider.example.net/", scope_with(), "submit")


# --- the scope file ------------------------------------------------------------------


@pytest.mark.parametrize("data", [
    {"version": 2, "sites": []},
    {"version": 1, "sites": [], "extra": 1},
    {"version": 1, "sites": [{**SITE, "host": "*.example.com"}]},
    {"version": 1, "sites": [{**SITE, "host": "10.0.0.5"}]},
    {"version": 1, "sites": [{**SITE, "host": "localhost"}]},
    {"version": 1, "sites": [{**SITE, "host": "intranet.local"}]},
    {"version": 1, "sites": [{**SITE, "host": "dealer.example.com/path"}]},
    {"version": 1, "sites": [{**SITE, "fill": False}]},  # submit needs fill
    {"version": 1, "sites": [{**SITE, "browse": False}]},  # fill needs browse
    {"version": 1, "sites": [{**SITE, "submit": "yes"}]},
    {"version": 1, "sites": [{**SITE, "approved_by": ""}]},
    {"version": 1, "sites": [{k: v for k, v in SITE.items() if k != "approved_by"}]},
    {"version": 1, "sites": [{**SITE, "approved_on": "tomorrow"}]},
    {"version": 1, "sites": [{**SITE, "form_hosts": ["*.provider.example"]}]},
    {"version": 1, "sites": [{**SITE, "surprise": True}]},
    {"version": 1, "sites": [SITE, SITE]},
    {"version": 1, "contact": {"password": "x"}, "sites": []},
    ["not", "an", "object"],
])
def test_unacceptable_scope_files_are_refused(data):
    with pytest.raises(scope.ScopeError):
        scope.parse_scope(data)


def test_scope_file_is_read_and_errors_do_not_quote_it(tmp_path: Path):
    good = tmp_path / "scope.json"
    good.write_text(json.dumps({"version": 1, "sites": [SITE]}), encoding="utf-8")
    assert scope.load_scope(good).sites[0].host == "dealer.example.com"
    bad = tmp_path / "bad.json"
    bad.write_text('{"version": 1, "sites": [{"host": "SECRET-VALUE-123"}]}', encoding="utf-8")
    with pytest.raises(scope.ScopeError) as caught:
        scope.load_scope(bad)
    assert "SECRET-VALUE-123" not in str(caught.value)
    broken = tmp_path / "broken.json"
    broken.write_text("{not json SECRET-VALUE-123", encoding="utf-8")
    with pytest.raises(scope.ScopeError) as caught:
        scope.load_scope(broken)
    assert "SECRET-VALUE-123" not in str(caught.value)
    with pytest.raises(scope.ScopeError):
        scope.load_scope(tmp_path / "missing.json")


def test_example_scope_file_is_valid_and_grants_nothing():
    example = scope.load_scope(Path(__file__).resolve().parent.parent / "scope.example.json")
    assert all(not (s.browse or s.fill or s.submit) for s in example.sites)


# --- approved test contact ------------------------------------------------------------

REAL_INBOX = SYNTHETIC_CONTACT.__class__(
    first_name="Test", last_name="Lead", email="qa.inbox@dealer-tests.com",
    phone="2025550123", message=SYNTHETIC_CONTACT.message)


def test_real_looking_email_is_refused_unless_approved():
    assert "TEST_EMAIL" in contact_problems(REAL_INBOX)
    assert "TEST_EMAIL" not in contact_problems(REAL_INBOX, "qa.inbox@dealer-tests.com")
    assert "TEST_EMAIL" not in contact_problems(REAL_INBOX, "QA.Inbox@Dealer-Tests.com")
    assert "TEST_EMAIL" in contact_problems(REAL_INBOX, "someone.else@dealer-tests.com")


def test_approval_does_not_relax_the_marking_as_a_test():
    unmarked = SYNTHETIC_CONTACT.__class__(
        first_name="Pat", last_name="Smith", email="qa.inbox@dealer-tests.com",
        phone="2025550123", message="Please call me back")
    problems = contact_problems(unmarked, "qa.inbox@dealer-tests.com")
    assert "name_must_include_Test" in problems and "TEST_MESSAGE" in problems


def test_approved_phone_must_match_exactly():
    contact = SYNTHETIC_CONTACT.__class__(
        first_name="Test", last_name="Lead", email="test.lead@example.com",
        phone="3125550142", message=SYNTHETIC_CONTACT.message)
    assert "TEST_PHONE" not in contact_problems(contact)  # 555-01xx, with an area code
    odd = SYNTHETIC_CONTACT.__class__(
        first_name="Test", last_name="Lead", email="test.lead@example.com",
        phone="3125559999", message=SYNTHETIC_CONTACT.message)
    assert "TEST_PHONE" in contact_problems(odd)
    assert "TEST_PHONE" not in contact_problems(odd, None, "(312) 555-9999")


# --- settings -------------------------------------------------------------------------


def test_compatibility_and_form_hosts_come_from_settings(tmp_path: Path):
    config = load_config(tmp_path / "none", environ={
        "COMPATIBILITY_MODE": "1", "AUTHORIZED_FORM_HOSTS": "127.0.0.1:6001, localhost:6002"})
    assert config.compatibility is True
    assert config.authorized_form_hosts == {"127.0.0.1:6001", "localhost:6002"}
    plain = load_config(tmp_path / "none", environ={})
    assert plain.compatibility is False and plain.authorized_form_hosts == frozenset()
