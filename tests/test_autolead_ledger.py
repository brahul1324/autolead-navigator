"""Duplicate protection across runs, checked against what the server really received."""

import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import fixture_forms as forms
import pytest
from fixture_sites import delayed, page, run_in_thread, serve

from autolead import ledger, runner
from autolead.config import Config
from autolead.models import Blocked, Outcome
from autolead.runner import run
from autolead.safety import parse_origin
from autolead.trace import Trace

ROOT = Path(__file__).parent.parent
THANKS = page("<h2>Thank you, your inquiry has been received.</h2>")
DUPLICATE = (Outcome.BLOCKED, "duplicate_submission_prevented")


def config_for(url: str, **overrides) -> Config:
    host = frozenset({parse_origin(url).host_port})
    settings = {
        "authorized_hosts": host, "authorized_submit_hosts": host, "submit_local": True,
        "content_wait_s": 2.0, "confirm_wait_s": 2.0, "submit_timeout_s": 8.0,
    } | overrides
    return Config(**settings)


def submit(url: str, **overrides):
    trace = Trace()
    result = run_in_thread(run, url, config_for(url, **overrides), trace)
    return result, trace


def outcome_of(run_result):
    return run_result[0].outcome, run_result[0].reason


def test_second_run_is_refused(live_url, leads):
    url = f"{live_url}/d/standard/"
    first, first_trace = submit(url)
    second, second_trace = submit(url)
    assert first.outcome == Outcome.CONFIRMED
    assert (second.outcome, second.reason) == DUPLICATE
    assert (second.submission_attempts, second.requests_transmitted, second.submitted) == (
        0, 0, False)
    assert len(leads) == 1
    assert first_trace.duplicate_protection["status"] == "confirmed"
    assert second_trace.duplicate_protection == {
        "test_session": "default", "status": "duplicate_prevented",
        "previous_state": "confirmed", "previous_execution_id": first_trace.execution_id,
    }


def test_a_new_test_session_permits_a_deliberate_repeat(live_url, leads):
    url = f"{live_url}/d/standard/"
    assert submit(url)[0].outcome == Outcome.CONFIRMED
    assert submit(url, test_session="round-2")[0].outcome == Outcome.CONFIRMED
    assert outcome_of(submit(url, test_session="round-2")) == DUPLICATE
    assert len(leads) == 2


def test_other_dealerships_are_not_affected(live_url, leads):
    assert submit(f"{live_url}/d/standard/")[0].outcome == Outcome.CONFIRMED
    assert submit(f"{live_url}/d/modal/")[0].outcome == Outcome.CONFIRMED
    assert len(leads) == 2


def test_the_same_site_by_another_name_is_still_refused(live_url, leads):
    port = live_url.rsplit(":", 1)[1]
    assert submit(f"{live_url}/d/standard/")[0].outcome == Outcome.CONFIRMED
    assert outcome_of(submit(f"http://localhost:{port}/d/standard/?again=1")) == DUPLICATE
    assert len(leads) == 1


@pytest.mark.parametrize(("scenario", "saved"), [("server-error", 0), ("unconfirmed", 1)])
def test_uncertain_submissions_are_never_repeated(app, live_url, leads, scenario, saved):
    posts = []
    from flask import request

    app.before_request(
        lambda: posts.append(request.path) if request.method == "POST" else None)
    url = f"{live_url}/d/{scenario}/"
    first, trace = submit(url)
    assert first.outcome == Outcome.SUBMISSION_UNCONFIRMED
    assert trace.duplicate_protection["status"] == "unconfirmed"
    second, second_trace = submit(url)
    assert (second.outcome, second.reason) == DUPLICATE
    assert second_trace.duplicate_protection["previous_state"] == "unconfirmed"
    assert len(posts) == 1 and len(leads) == saved


@pytest.mark.parametrize("send", [
    delayed(5, THANKS), lambda: None, (403, {}, "Access denied"),
    (200, {}, "<p role='alert'>Please enter a phone number.</p>"),
], ids=["timeout", "dropped", "refused_403", "error_text_with_200"])
def test_every_doubtful_ending_stays_on_record(send):
    with serve(forms.dealership(forms.simple_form(), {"/send": send})) as site:
        url = site.url + "/"
        submit(url, submit_timeout_s=1.5)
        assert outcome_of(submit(url)) == DUPLICATE
    assert site.posts == ["POST /send"]


@pytest.mark.parametrize("status", [400, 422])
def test_a_rejected_submission_is_never_sent_again(status):
    """"Rejected" is only the site's word: it may have saved the inquiry first."""
    saved = []

    def save_then_reject():
        saved.append(1)
        return (status, {}, "<p role='alert'>Please correct the errors. Email is invalid.</p>")

    with serve(forms.dealership(forms.simple_form(), {"/send": save_then_reject})) as site:
        url = site.url + "/"
        first, trace = submit(url)
        assert first.outcome == Outcome.VALIDATION_FAILED
        assert trace.duplicate_protection["status"] == "unconfirmed"
        for _ in range(2):
            assert outcome_of(submit(url)) == DUPLICATE
    assert site.posts == ["POST /send"] and len(saved) == 1


def test_rejection_by_the_simulator_stays_on_record(live_url, leads):
    url = f"{live_url}/d/validation-error/"
    assert submit(url)[0].outcome == Outcome.VALIDATION_FAILED
    assert outcome_of(submit(url)) == DUPLICATE
    assert leads == []


def test_nothing_sent_means_nothing_blocked(monkeypatch):
    original = runner.submit_once
    with serve(forms.dealership(forms.simple_form(), {"/send": THANKS})) as site:
        url = site.url + "/"

        def explode(*args):
            raise RuntimeError("boom")

        monkeypatch.setattr(runner, "submit_once", explode)
        result, trace = submit(url)
        assert result.outcome == Outcome.ERROR
        assert trace.duplicate_protection["status"] == "released_nothing_sent"
        monkeypatch.setattr(runner, "submit_once", original)
        assert submit(url)[0].outcome == Outcome.CONFIRMED
    assert site.posts == ["POST /send"]


def test_crash_after_sending_stays_on_record(monkeypatch):
    def fail_after_traffic(session, before):
        session.pause(800)
        raise RuntimeError("boom")

    monkeypatch.setattr(runner, "verify_confirmation", fail_after_traffic)
    with serve(forms.dealership(forms.simple_form(), {"/send": THANKS})) as site:
        url = site.url + "/"
        result, trace = submit(url)
        assert result.outcome == Outcome.SUBMISSION_UNCONFIRMED
        assert trace.duplicate_protection["status"] == "unconfirmed"
        assert outcome_of(submit(url)) == DUPLICATE
    assert site.posts == ["POST /send"]


def test_reservation_exists_before_anything_is_sent(separate_ledger):
    seen = []

    def check_then_answer():
        import sqlite3
        from contextlib import closing

        with closing(sqlite3.connect(separate_ledger)) as connection:
            seen.extend(connection.execute("SELECT state FROM submissions").fetchall())
        return THANKS

    with serve(forms.dealership(forms.simple_form(), {"/send": check_then_answer})) as site:
        assert submit(site.url + "/")[0].outcome == Outcome.CONFIRMED
    assert seen == [("reserved",), ("reserved",)]  # both keys, while the request arrived


def test_damaged_ledger_means_nothing_is_sent(tmp_path, live_url, leads):
    broken = tmp_path / "broken.db"
    broken.write_bytes(b"not a database" * 100)
    result, trace = submit(f"{live_url}/d/standard/", ledger_path=broken)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "ledger_unavailable")
    assert trace.duplicate_protection["status"] == "ledger_unavailable"
    assert result.requests_transmitted == 0 and leads == []


def wrong_columns(path):
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE submissions (something TEXT)")
        connection.commit()


def cut_in_half(path):
    ledger.Ledger(path).reserve(["a", "b"], "20261210T000000Z-00000000", "default")
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2 + 7])


@pytest.mark.parametrize("damage", [
    wrong_columns, cut_in_half, lambda path: path.mkdir(),
], ids=["wrong_columns", "truncated", "folder_in_the_way"])
def test_other_kinds_of_damage_also_stop_the_run(tmp_path, live_url, leads, damage):
    path = tmp_path / "ledger.db"
    damage(path)
    result, _ = submit(f"{live_url}/d/standard/", ledger_path=path)
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "ledger_unavailable")
    assert result.requests_transmitted == 0 and leads == []


def test_ledger_failing_after_sending_keeps_the_reservation(monkeypatch, live_url, leads):
    def fail(*args):
        raise Blocked("ledger_unavailable")

    monkeypatch.setattr(ledger.Ledger, "finish", fail)
    url = f"{live_url}/d/standard/"
    result, trace = submit(url)
    assert result.outcome == Outcome.CONFIRMED  # the truth about the submission
    assert trace.duplicate_protection["status"] == "update_failed_reservation_kept"
    assert outcome_of(submit(url)) == DUPLICATE
    assert len(leads) == 1


def test_invalid_session_name_is_refused(live_url, leads):
    result, _ = submit(f"{live_url}/d/standard/", test_session="a b/../c")
    assert (result.outcome, result.reason) == (Outcome.BLOCKED, "invalid_test_session")
    assert leads == []


@pytest.mark.parametrize("flags", [[], ["--form-test"]], ids=["discovery", "form_test"])
def test_non_submitting_modes_never_touch_the_ledger(live_url, separate_ledger, flags):
    url = f"{live_url}/d/standard/"
    run_in_thread(run, url, config_for(url, submit_local=False, form_test=bool(flags)))
    assert not separate_ledger.exists()


# --- Separate processes ------------------------------------------------------

# The real command line, in its own process, using a ledger chosen by the test.
LAUNCH = (
    "import sys, pathlib; from autolead import ledger; "
    "ledger.DEFAULT_PATH = pathlib.Path(sys.argv[1]); "
    "from autolead.cli import main; sys.exit(main(sys.argv[2:]))"
)


def start_cli(ledger_path, live_url, scenario):
    host_port = live_url.removeprefix("http://")
    return subprocess.Popen(
        [sys.executable, "-c", LAUNCH, str(ledger_path), f"{live_url}/d/{scenario}/",
         "--authorize", host_port, "--submit-local", "--authorize-submit", host_port],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


def finish(process):
    output, _ = process.communicate(timeout=120)
    return process.returncode, output


def command_for(launch, ledger_path, url):
    host_port = url.removeprefix("http://").split("/")[0]
    return [sys.executable, "-c", launch, str(ledger_path), url,
            "--authorize", host_port, "--submit-local", "--authorize-submit", host_port]


def test_process_killed_while_waiting_for_the_answer(tmp_path):
    """A real kill, after the dealership has the data and before any verdict."""
    path = tmp_path / "ledger.db"
    with serve(forms.dealership(forms.simple_form(), {"/send": delayed(15, THANKS)})) as site:
        command = command_for(LAUNCH, path, site.url + "/")
        process = subprocess.Popen(
            command, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 60
        while not site.posts and time.monotonic() < deadline:
            time.sleep(0.05)
        process.kill()
        process.wait(timeout=30)
        assert site.posts == ["POST /send"]
        again = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert again.returncode == 3 and "duplicate_submission_prevented" in again.stdout
    assert site.posts == ["POST /send"]


def test_process_that_dies_between_reserving_and_sending(tmp_path):
    """Nothing was sent, but the program cannot know that later: it stays refused."""
    path = tmp_path / "ledger.db"
    dies = (
        "import os, sys, pathlib; from autolead import ledger, runner; "
        "ledger.DEFAULT_PATH = pathlib.Path(sys.argv[1]); "
        "runner.submit_once = lambda *a: os._exit(9); "
        "from autolead.cli import main; sys.exit(main(sys.argv[2:]))"
    )
    with serve(forms.dealership(forms.simple_form(), {"/send": THANKS})) as site:
        url = site.url + "/"
        first = subprocess.run(
            command_for(dies, path, url), cwd=ROOT, capture_output=True, timeout=120)
        assert first.returncode == 9
        again = subprocess.run(
            command_for(LAUNCH, path, url), cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert again.returncode == 3 and "duplicate_submission_prevented" in again.stdout
    assert site.posts == []


def test_a_restarted_program_remembers(tmp_path, live_url, leads):
    path = tmp_path / "ledger.db"
    assert finish(start_cli(path, live_url, "standard"))[0] == 0
    code, output = finish(start_cli(path, live_url, "standard"))
    assert code == 3 and "duplicate_submission_prevented" in output
    assert len(leads) == 1


def test_simultaneous_runs_send_only_once(tmp_path, live_url, leads):
    path = tmp_path / "ledger.db"
    processes = [start_cli(path, live_url, "standard") for _ in range(3)]
    results = [finish(p) for p in processes]
    assert sorted(code for code, _ in results) == [0, 3, 3], results
    assert len(leads) == 1
