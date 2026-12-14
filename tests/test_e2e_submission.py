"""End-to-end submission against the local simulator.

Each result is checked against what the SIMULATOR actually recorded, not just
what the tool reports. These are simulated submissions, never real dealership ones.
"""

import json

import pytest
from fixture_sites import run_in_thread
from flask import request

from autolead.cli import main
from autolead.config import Config
from autolead.models import SYNTHETIC_CONTACT, Outcome
from autolead.runner import run
from autolead.safety import parse_origin
from simulator.scenarios import NEW_VEHICLES, SCENARIOS

CONFIRMED = (Outcome.CONFIRMED, "new_success_message")

# scenario: (outcome, reason, POST requests received, leads saved)
EXPECTED = {
    "standard": (*CONFIRMED, 1, 1),
    "dropdown": (*CONFIRMED, 1, 1),
    "js-inventory": (*CONFIRMED, 1, 1),
    "layout-table": (*CONFIRMED, 1, 1),
    "layout-list": (*CONFIRMED, 1, 1),
    "modal": (*CONFIRMED, 1, 1),
    "iframe": (*CONFIRMED, 1, 1),
    "required-fields": (Outcome.CONSENT_REQUIRED, "mandatory_consent_not_accepted", 0, 0),
    "slow": (*CONFIRMED, 1, 1),
    "validation-error": (Outcome.VALIDATION_FAILED, "site_rejected_input", 1, 0),
    "server-error": (Outcome.SUBMISSION_UNCONFIRMED, "server_error", 1, 0),
    "unconfirmed": (Outcome.SUBMISSION_UNCONFIRMED, "no_confirmation_evidence", 1, 1),
    "no-inventory": (Outcome.NOT_FOUND, "no_inventory_link", 0, 0),
    "empty-inventory": (Outcome.NOT_FOUND, "empty_inventory", 0, 0),
    "captcha": (Outcome.BLOCKED, "captcha", 0, 0),
}


def submit_config(url: str) -> Config:
    host = frozenset({parse_origin(url).host_port})
    return Config(authorized_hosts=host, authorized_submit_hosts=host, submit_local=True,
                  content_wait_s=2.0, confirm_wait_s=3.0)


def submit(url: str):
    return run_in_thread(run, url, submit_config(url))


@pytest.fixture
def posts(app):
    """Paths of every POST the simulator receives."""
    received = []
    app.before_request(
        lambda: received.append(request.path) if request.method == "POST" else None)
    return received


def test_every_scenario_has_a_submission_expectation():
    assert EXPECTED.keys() == SCENARIOS.keys()


@pytest.mark.parametrize("scenario_id", EXPECTED)
def test_scenario(posts, live_url, leads, scenario_id):
    outcome, reason, post_count, lead_count = EXPECTED[scenario_id]
    result = submit(f"{live_url}/d/{scenario_id}/")

    assert (result.outcome, result.reason) == (outcome, reason), result
    # Simulator-side truth.
    assert len(posts) == post_count, posts
    assert len(leads) == lead_count
    # The tool's account must agree with it.
    assert result.submission_attempts == post_count
    assert result.requests_transmitted == post_count
    assert result.submitted is bool(post_count)
    assert result.environment == "local-simulated"
    assert result.real_dealership_submission is False

    if post_count:
        assert posts == [f"/d/{scenario_id}/inquiry/{NEW_VEHICLES[0].id}"]
        assert result.stages[-1] == "submit_clicked"
    else:
        assert result.filled_fields == []
    if outcome == Outcome.CONFIRMED:
        assert result.confirmation["reference"] == leads[0]["reference"]
        assert result.confirmation["success_messages"]


@pytest.mark.parametrize("scenario_id", ["standard", "dropdown", "layout-table"])
def test_lead_contains_only_the_synthetic_details(live_url, leads, scenario_id):
    assert submit(f"{live_url}/d/{scenario_id}/").outcome == Outcome.CONFIRMED
    values = leads[0]["fields"].values()
    allowed = {
        SYNTHETIC_CONTACT.first_name, SYNTHETIC_CONTACT.last_name,
        SYNTHETIC_CONTACT.full_name, SYNTHETIC_CONTACT.email,
        SYNTHETIC_CONTACT.phone, SYNTHETIC_CONTACT.message,
    }
    assert set(values) <= allowed


def test_a_second_run_does_not_send_again(live_url, leads):
    """The ledger extends at-most-once across runs (see test_autolead_ledger.py)."""
    assert submit(f"{live_url}/d/standard/").outcome == Outcome.CONFIRMED
    second = submit(f"{live_url}/d/standard/")
    assert (second.outcome, second.reason) == (Outcome.BLOCKED, "duplicate_submission_prevented")
    assert len(leads) == 1


def test_cli_submission(live_url, leads, capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AUTHORIZED_HOSTS", raising=False)
    monkeypatch.delenv("AUTHORIZED_SUBMIT_HOSTS", raising=False)
    host_port = live_url.removeprefix("http://")
    code = run_in_thread(main, [
        f"{live_url}/d/modal/", "--authorize", host_port,
        "--submit-local", "--authorize-submit", host_port,
    ])
    output = json.loads(capsys.readouterr().out)
    assert code == 0
    assert output["outcome"] == "CONFIRMED"
    assert output["environment"] == "local-simulated"
    assert output["submission_attempts"] == 1
    assert len(leads) == 1


@pytest.mark.parametrize("flags", [[], ["--form-test"]], ids=["default", "form_test"])
def test_cli_never_submits_without_the_submit_flag(
    live_url, leads, posts, capsys, monkeypatch, tmp_path, flags
):
    monkeypatch.chdir(tmp_path)
    host_port = live_url.removeprefix("http://")
    monkeypatch.setenv("AUTHORIZED_SUBMIT_HOSTS", host_port)  # authorization alone
    run_in_thread(main, [f"{live_url}/d/standard/", "--authorize", host_port, *flags])
    assert json.loads(capsys.readouterr().out)["submitted"] is False
    assert leads == [] and posts == []
