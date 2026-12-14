"""Unit tests for reports, redaction, the dashboard, contact settings and the ledger."""

import csv
import io
import json
import re
import sqlite3
import threading
from datetime import datetime, timedelta

import pytest

from autolead import dashboard, ledger, report
from autolead.cli import EXIT_CODES, main
from autolead.config import Config, load_config
from autolead.contact import contact_from_settings, contact_problems
from autolead.dashboard_assets import SCRIPT
from autolead.models import SYNTHETIC_CONTACT, Blocked, Contact, Outcome, RunResult, StopRun
from autolead.redact import safe_url, scrub, scrub_tree
from autolead.trace import EXECUTION_ID, Trace

CONFIGURED = Contact(
    first_name="Robin", last_name="Test", email="robin.qa@example.org",
    phone="(312) 555-0142", message="TEST - please ignore this practice inquiry.",
)


def make_record(outcome=Outcome.CONFIRMED, mode="submit_local", config=None, **changes):
    config = config or Config()
    trace = Trace()
    with trace.stage("authorization"):
        pass
    trace.finished_at = trace.started_at
    values = {"mode": mode, "outcome": outcome, "reason": "x", "duration_s": 1.0} | changes
    result = RunResult(start_url="http://127.0.0.1:5055/start", **values)
    return report.build_record(result, trace, config, EXIT_CODES.get(outcome, 4))


def sent(outcome, **changes):
    return make_record(outcome, submission_attempts=1, requests_transmitted=1,
                       submitted=True, **changes)


@pytest.fixture
def folder(tmp_path):
    folder = report.ReportFolder(tmp_path / "reports")
    folder.prepare()
    return folder


def save(folder, *records):
    for record in records:
        path = folder.artifact("executions", record["execution_id"], ".json")
        path.write_text(json.dumps(record), encoding="utf-8")


# --- Schema ------------------------------------------------------------------


def test_report_has_the_documented_structure():
    record = make_record()
    assert set(record) == {
        "schema_version", "execution_id", "started_at", "finished_at", "duration_s",
        "environment", "mode", "real_dealership_submission", "outcome", "reason", "exit_code",
        "failure", "target", "stages", "discovery", "form", "submission", "safety",
        "duplicate_protection", "contact_source", "artifacts",
    }
    assert record["schema_version"] == 1
    assert record["environment"] == "local-simulated"
    assert record["real_dealership_submission"] is False
    assert set(record["stages"][0]) == {"name", "status", "reason", "duration_s"}
    assert report.is_valid_record(record)
    json.dumps(record)


def test_execution_ids_are_unique():
    ids = {Trace().execution_id for _ in range(200)}
    assert len(ids) == 200
    assert all(EXECUTION_ID.fullmatch(i) for i in ids)


def test_timestamps_are_utc_with_a_timezone():
    moment = datetime.fromisoformat(make_record()["started_at"])
    assert moment.utcoffset() == timedelta(0)


def test_stage_records_how_it_ended():
    trace = Trace()
    with trace.stage("fine"):
        pass
    with pytest.raises(StopRun), trace.stage("stops"):
        raise StopRun("some_reason")
    with pytest.raises(KeyError), trace.stage("breaks"):
        raise KeyError("private detail")
    assert [(s["name"], s["status"], s["reason"]) for s in trace.stages] == [
        ("fine", "completed", None),
        ("stops", "stopped", "some_reason"),
        ("breaks", "failed", "KeyError"),  # the type only, never the message
    ]


@pytest.mark.parametrize(("outcome", "reason", "category"), [
    (Outcome.CONFIRMED, "new_success_message", None),
    (Outcome.VEHICLE_FOUND, "details_page_verified", None),
    (Outcome.FORM_READY, "filled_offline_not_submitted", None),
    (Outcome.SUBMISSION_UNCONFIRMED, "server_error", "uncertain_submission"),
    (Outcome.CONSENT_REQUIRED, "mandatory_consent_not_accepted", "consent"),
    (Outcome.VALIDATION_FAILED, "site_rejected_input", "validation"),
    (Outcome.NOT_FOUND, "no_inventory_link", "discovery"),
    (Outcome.NOT_FOUND, "ambiguous_inquiry_form", "form_detection"),
    (Outcome.BLOCKED, "captcha", "bot_protection"),
    (Outcome.BLOCKED, "submission_refused_http_403", "bot_protection"),
    (Outcome.BLOCKED, "submission_not_authorized", "authorization"),
    (Outcome.BLOCKED, "unsafe_contact_details: TEST_EMAIL", "configuration"),
    (Outcome.BLOCKED, "duplicate_submission_prevented", "duplicate_protection"),
    (Outcome.BLOCKED, "ledger_unavailable", "ledger"),
    (Outcome.BLOCKED, "unsupported_method", "safety_block"),
    (Outcome.ERROR, "page_timeout", "connectivity"),
    (Outcome.ERROR, "unexpected: KeyError", "internal_error"),
])
def test_failure_categories_have_advice(outcome, reason, category):
    assert report.categorize(outcome, reason) == category
    if category:
        assert report.DIAGNOSTICS[category]


# --- Redaction ---------------------------------------------------------------


@pytest.mark.parametrize(("text", "secret"), [
    ("Mail jane.doe@gmail.com now", "jane.doe"),
    ("Call (415) 867-5309 today", "867-5309"),
    ("Call +1 415 867 5309", "867"),
    ("password: hunter2secret", "hunter2"),
    ("api_key=ABCD1234EFGH", "ABCD1234"),
    ("Authorization: Bearer abc123def456ghi789", "abc123def456"),
    ("id a1b2c3d4e5f6a7b8c9d0e1f2a3b4", "a1b2c3d4"),
    ("see http://x.test/p?user=jane&sid=998877#top", "jane"),
    ("link /thanks?email=someone&x=1", "someone"),
])
def test_sensitive_text_is_removed(text, secret):
    assert secret not in scrub(text)


@pytest.mark.parametrize("text", [
    "2027 Acme Bolt",
    "MSRP $25,000",
    "mandatory_consent_not_accepted",
    "Thank you, your inquiry has been received.",
])
def test_ordinary_text_is_kept(text):
    assert scrub(text) == text


def test_url_keeps_its_shape_but_loses_values():
    url = "http://user:pw@127.0.0.1:5055/car/7?token=abc&email=a@b.com#section"
    assert safe_url(url) == (
        "http://127.0.0.1:5055/car/7?token=[redacted]&email=[redacted]")


def test_control_characters_are_removed():
    assert scrub("a\x00b\x1b[31mc\u202ed") == "ab[31mcd"


@pytest.mark.parametrize("contact", [SYNTHETIC_CONTACT, CONFIGURED], ids=["default", "custom"])
def test_no_contact_value_survives_in_a_report(contact):
    echo = f"{contact.full_name} {contact.email.upper()} {contact.phone} {contact.message}"
    record = make_record(
        config=Config(contact=contact),
        vehicle_title=echo,
        vehicle_url=f"http://127.0.0.1:5055/{contact.email}?m={contact.message}",
        confirmation={"success_messages": [echo], "reference": contact.phone,
                      "error_messages": [echo]},
        consent_required=[echo],
        field_mapping=[{"field": echo, "role": "email", "required": True, "action": "fill"}],
    )
    text = json.dumps(record).lower()
    for value in (contact.email, contact.phone, contact.message, contact.full_name):
        assert value.lower() not in text


def test_our_own_identifiers_are_not_mistaken_for_secrets():
    record = {"execution_id": "20261209T101500Z-0a1b2c3d",
              "started_at": "2026-12-09T10:15:00.000+00:00", "reference": "SIM-12345678"}
    assert scrub_tree(record) == record


# --- Files and paths ---------------------------------------------------------


def test_folder_is_created_and_hidden_from_git(folder):
    assert (folder.root / ".gitignore").read_text() == "*\n"
    folder.prepare()  # using it again is fine


def test_folder_with_other_files_is_refused(tmp_path):
    (tmp_path / "important.txt").write_text("keep me")
    with pytest.raises(report.ReportError):
        report.ReportFolder(tmp_path).prepare()
    assert [p.name for p in tmp_path.iterdir()] == ["important.txt"]


def test_a_file_cannot_be_the_report_folder(tmp_path):
    target = tmp_path / "file"
    target.write_text("x")
    with pytest.raises(report.ReportError):
        report.ReportFolder(target).prepare()


@pytest.mark.parametrize("execution_id", [
    "../outside", "..\\outside", "C:\\temp\\x", "20261209T101500Z-0a1b2c3d/../../x", "", "con",
])
def test_artifact_names_cannot_leave_the_folder(folder, execution_id):
    with pytest.raises(report.ReportError):
        folder.artifact("executions", execution_id, ".json")


def test_paths_cannot_leave_the_folder(folder):
    with pytest.raises(report.ReportError):
        folder.path("..", "x")
    with pytest.raises(report.ReportError):
        folder.artifact("..", Trace().execution_id, ".json")


def test_failed_write_keeps_the_old_file_and_no_leftovers(tmp_path, monkeypatch):
    target = tmp_path / "report.json"
    report.atomic_write(target, b"old")

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(report.os, "replace", fail)
    with pytest.raises(OSError):
        report.atomic_write(target, b"new")
    assert target.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["report.json"]


def test_damaged_files_are_counted_not_trusted(folder):
    good = make_record()
    save(folder, good)
    (folder.root / "executions" / "broken.json").write_text("{not json")
    (folder.root / "executions" / "other.json").write_text('{"schema_version": 1}')
    for change in ({"failure": {}}, {"stages": ["text"]}):
        damaged_record = make_record() | change
        save(folder, damaged_record)
    records, unreadable = report.load_records(folder)
    assert [r["execution_id"] for r in records] == [good["execution_id"]]
    assert unreadable == 4
    assert "4 report file(s) could not be read" in dashboard.rebuild(folder).read_text("utf-8")


# --- CSV ---------------------------------------------------------------------


@pytest.mark.parametrize("value", [
    "=1+1", "+1", "-1", "@SUM(A1)", "  =cmd", "\t=1", "\r\n=1", "\uff1d1+1",
    '=HYPERLINK("http://x","click")',
])
def test_formulas_are_neutralised(value):
    assert report.csv_safe(value).startswith("'")


def test_numbers_and_normal_text_are_unchanged():
    assert report.csv_safe(3) == 3
    assert report.csv_safe(1.5) == 1.5
    assert report.csv_safe("2027 Acme Bolt") == "2027 Acme Bolt"
    assert report.csv_safe(None) == ""


def test_csv_has_one_safe_row_per_run():
    records = [make_record(vehicle_title='=HYPERLINK("x")'), make_record(Outcome.ERROR)]
    text = report.csv_bytes(records).decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))
    assert list(rows[0]) == list(report.CSV_COLUMNS)
    assert [r["execution_id"] for r in rows] == [r["execution_id"] for r in records]
    assert rows[0]["vehicle_title"] == '\'=HYPERLINK("x")'
    assert rows[1]["outcome"] == "ERROR"


# --- Metrics -----------------------------------------------------------------


def sample_records():
    return [
        sent(Outcome.CONFIRMED),
        sent(Outcome.CONFIRMED),
        sent(Outcome.SUBMISSION_UNCONFIRMED),
        sent(Outcome.VALIDATION_FAILED),
        make_record(Outcome.BLOCKED, reason="captcha"),  # submission run, nothing sent
        make_record(Outcome.VEHICLE_FOUND, mode="discovery"),
        make_record(Outcome.NOT_FOUND, mode="discovery", reason="empty_inventory"),
        make_record(Outcome.FORM_READY, mode="form_test"),
    ]


def test_each_mode_is_measured_against_its_own_runs():
    figures = dashboard.metrics(sample_records())
    assert figures["total"] == 8
    assert figures["submit_local"] == {
        "runs": 5, "attempts": 4, "requests_transmitted": 4, "runs_that_sent": 4,
        "confirmed": 2, "unconfirmed": 1, "responses": 0,
    }
    assert figures["discovery"] == {"runs": 2, "vehicle_found": 1}
    assert figures["form_test"] == {"runs": 1, "form_ready": 1, "consent_required": 0}
    assert figures["failures"]["bot_protection"] == 1


def test_percentages_state_their_denominator():
    assert dashboard.ratio(2, 5) == "2 of 5 (40%)"
    assert dashboard.ratio(0, 0) == "no runs"
    html = dashboard.mode_summary(dashboard.metrics(sample_records()), "submit_local")
    assert "2 of 5 (40%)" in html  # of all submission runs
    assert "2 of 4 (50%)" in html  # of runs that sent something


def test_no_data_means_no_made_up_figures():
    figures = dashboard.metrics([])
    assert figures["total"] == 0
    assert figures["durations"] == {"discovery": None, "form_test": None, "submit_local": None}
    assert "no runs" in dashboard.mode_summary(figures, "submit_local")


def test_duration_summary():
    records = [make_record(duration_s=s) for s in (1.0, 2.0, 9.0)]
    assert dashboard.durations(records) == {
        "runs": 3, "fastest": 1.0, "median": 2.0, "average": 4.0, "slowest": 9.0}


def test_environments_are_never_added_together(folder):
    other = sent(Outcome.CONFIRMED) | {"environment": "another-environment"}
    records = [sent(Outcome.CONFIRMED), sent(Outcome.CONFIRMED), other]
    for environment, count in (("local-simulated", 2), ("another-environment", 1)):
        html = dashboard.view(records, environment, "all")
        assert f"<b>{count}</b><span>executions in this view</span>" in html
    page = dashboard.render(records, 0, folder)
    assert 'value="another-environment"' in page
    assert 'value="all">All modes' in page  # but there is no "all environments"
    assert "All environments" not in page


# --- Dashboard safety --------------------------------------------------------

HOSTILE = '<script>alert(1)</script><img src=x onerror=alert(2)>"\'</td></details>'


def test_website_text_cannot_become_html(folder):
    record = make_record(vehicle_title="x")
    # Put hostile text everywhere, as if the report file had been tampered with.
    record["discovery"] |= {"vehicle_title": HOSTILE, "vehicle_url": "javascript:alert(3)"}
    record["reason"] = HOSTILE
    record["environment"] = HOSTILE
    record["stages"] = [{"name": HOSTILE, "status": HOSTILE, "reason": HOSTILE,
                         "duration_s": HOSTILE}]
    record["form"]["field_mapping"] = [{"field": HOSTILE, "role": HOSTILE, "action": HOSTILE}]
    record["form"]["consent_required"] = [HOSTILE]
    record["submission"]["confirmation"] = {"success_messages": [HOSTILE], "reference": HOSTILE}
    record["artifacts"] = {"json": "javascript:alert(4)"}
    page = dashboard.render([record], 0, folder)
    assert page.count("<script>") == 1  # only our own
    assert "<img" not in page
    assert 'href="javascript' not in page
    assert "&lt;script&gt;alert(1)" in page


def test_page_allows_only_its_own_script_and_nothing_external(folder):
    page = dashboard.render([make_record()], 0, folder)
    assert "default-src 'none'" in page and "script-src 'sha256-" in page
    assert not re.search(r"(src|href)=\"(https?:)?//", page)
    assert "<form" not in page
    # The only button exports what is already on the page.
    assert page.count("<button") == 1
    assert 'type="button" class="button" id="export"' in page
    for sender in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", ".submit("):
        assert sender not in SCRIPT


def test_rebuild_writes_csv_and_dashboard(folder):
    save(folder, *sample_records())
    path = dashboard.rebuild(folder)
    assert path == folder.root / "dashboard.html"
    assert "from 8 report file(s)" in path.read_text(encoding="utf-8")
    assert (folder.root / "executions.csv").is_file()


def test_dashboard_command_without_reports(tmp_path, capsys):
    assert dashboard.main([str(tmp_path / "nothing")]) == 1
    assert not (tmp_path / "nothing").exists()


# --- Dashboard figures and labels --------------------------------------------


@pytest.mark.parametrize(("outcome", "reason", "group"), [
    (Outcome.CONFIRMED, "new_success_message", "success"),
    (Outcome.VEHICLE_FOUND, "details_page_verified", "success"),
    (Outcome.CONSENT_REQUIRED, "mandatory_consent_not_accepted", "safety_stop"),
    (Outcome.BLOCKED, "captcha", "safety_stop"),
    (Outcome.BLOCKED, "duplicate_submission_prevented", "safety_stop"),
    (Outcome.BLOCKED, "submission_not_authorized", "safety_stop"),
    (Outcome.BLOCKED, "unsupported_method", "safety_stop"),
    (Outcome.BLOCKED, "ledger_unavailable", "error"),  # protective, but something broke
    (Outcome.ERROR, "page_timeout", "error"),
    (Outcome.ERROR, "unexpected: KeyError", "error"),
    (Outcome.SUBMISSION_UNCONFIRMED, "server_error", "uncertain"),
    (Outcome.NOT_FOUND, "empty_inventory", "not_completed"),
    (Outcome.VALIDATION_FAILED, "site_rejected_input", "not_completed"),
])
def test_safety_stops_are_told_apart_from_failures(outcome, reason, group):
    assert dashboard.result_group(make_record(outcome, reason=reason)) == group


def test_result_groups_account_for_every_run():
    figures = dashboard.metrics(sample_records())
    assert sum(figures["groups"].values()) == figures["total"] == 8
    assert figures["groups"] == {
        "success": 4, "uncertain": 1, "not_completed": 2, "safety_stop": 1}


def test_donut_shows_every_count():
    html = dashboard.donut(dashboard.metrics(sample_records())["groups"])
    assert html.count("<circle") == 4  # empty groups draw nothing
    assert "Successful<b>4</b>" in html and "Unexpected failure<b>0</b>" in html
    assert 'aria-label="Result distribution of 8 runs' in html


def test_stage_times_are_averaged_over_runs_that_reached_them():
    first, second = make_record(), make_record()
    first["stages"] = [{"name": "a", "duration_s": 1.0}, {"name": "b", "duration_s": 5.0}]
    second["stages"] = [{"name": "a", "duration_s": 3.0}, {"name": "b", "duration_s": "?"}]
    assert dashboard.stage_times([first, second]) == [("a", 2.0, 2), ("b", 5.0, 1)]


def test_no_pass_rate_without_expectations(folder):
    save(folder, *sample_records())
    page = dashboard.rebuild(folder).read_text(encoding="utf-8")
    assert "Expected outcomes" not in page and "ended as expected" not in page


def test_pass_rate_counts_only_runs_with_an_expectation(folder):
    records = [sent(Outcome.CONFIRMED), sent(Outcome.CONFIRMED), sent(Outcome.CONFIRMED)]
    save(folder, *records)
    expected = {records[0]["execution_id"]: "CONFIRMED",
                records[1]["execution_id"]: "BLOCKED"}
    (folder.root / "expectations.json").write_text(json.dumps(expected))
    rate = dashboard.pass_rate(records, expected)
    assert (rate["matched"], rate["checked"], rate["without_expectation"]) == (1, 2, 1)
    assert rate["mismatches"] == [(records[1]["execution_id"], "BLOCKED", "CONFIRMED")]
    page = dashboard.rebuild(folder).read_text(encoding="utf-8")
    assert "1 of 2 (50%)" in page and "ended as expected" in page
    assert "could not be used" not in page


@pytest.mark.parametrize("content", [
    "{not json", '["a list"]', '{"not-an-id": "CONFIRMED"}',
    '{"20261209T101500Z-0a1b2c3d": "GREAT"}', '{"20261209T101500Z-0a1b2c3d": ["CONFIRMED"]}',
])
def test_unusable_expectations_are_ignored_and_announced(folder, content):
    save(folder, make_record())
    (folder.root / "expectations.json").write_text(content)
    page = dashboard.rebuild(folder).read_text(encoding="utf-8")
    assert "could not be used" in page and "ended as expected" not in page


def test_simulated_runs_are_labelled(folder):
    page = dashboard.render([sent(Outcome.CONFIRMED)], 0, folder)
    assert "Simulated environment" in page
    assert "None is a real dealership submission" in page
    assert "simulated inquiries the site acknowledged" in page


def test_other_environments_are_not_called_simulated(folder):
    other = sent(Outcome.CONFIRMED) | {"environment": "another-environment"}
    page = dashboard.render([other], 0, folder)
    assert "Check the environment" in page
    assert "None is a real dealership submission" not in page
    assert "simulated inquiries the site acknowledged" not in dashboard.view(
        [other], "another-environment", "submit_local")


def test_exported_rows_keep_formula_protection(folder):
    record = make_record(vehicle_title='=HYPERLINK("x")')
    header, row = dashboard.csv_lines(record)
    assert header.split(",") == list(report.CSV_COLUMNS)
    assert next(csv.DictReader(io.StringIO(f"{header}\n{row}")))["vehicle_title"] == (
        '\'=HYPERLINK("x")')
    assert "&#x27;=HYPERLINK" in dashboard.run_details(record, folder)


# --- Contact settings --------------------------------------------------------


def test_defaults_are_safe():
    assert contact_problems(SYNTHETIC_CONTACT) == []
    assert contact_from_settings({}) == SYNTHETIC_CONTACT
    assert contact_from_settings({"TEST_EMAIL": "  "}) == SYNTHETIC_CONTACT


def test_settings_replace_only_what_they_name(tmp_path):
    env = tmp_path / ".env"
    env.write_text("TEST_EMAIL=qa@shop.test\n", encoding="utf-8")
    contact = load_config(env, environ={}).contact
    assert contact.email == "qa@shop.test"
    assert contact.phone == SYNTHETIC_CONTACT.phone
    assert contact_problems(contact) == []
    assert contact_problems(CONFIGURED) == []


@pytest.mark.parametrize(("setting", "value"), [
    ("TEST_EMAIL", "someone@gmail.com"),
    ("TEST_EMAIL", "someone@example.com.evil.net"),
    ("TEST_EMAIL", "someone@notexample.com"),
    ("TEST_EMAIL", "a@example.com, b@gmail.com"),
    ("TEST_EMAIL", "not-an-email"),
    ("TEST_PHONE", "415-867-5309"),
    ("TEST_PHONE", "555-0200"),
    ("TEST_PHONE", "call 555-0100"),
    ("TEST_PHONE", "+44 20 7946 0958"),
    ("TEST_MESSAGE", "I want to buy this car."),
    ("TEST_MESSAGE", "test lowercase marker is not clear enough"),
    ("TEST_MESSAGE", "TESTING the water, call me"),
    ("TEST_MESSAGE", "TEST see http://spam.example"),
    ("TEST_MESSAGE", "TEST write to me@gmail.com"),
    ("TEST_MESSAGE", "TEST " + "x" * 600),
    ("TEST_FIRST_NAME", "=cmd"),
    ("TEST_LAST_NAME", "Smith"),  # nothing then says it is a test
])
def test_unsafe_contact_values_are_rejected(setting, value):
    settings = {setting: value}
    if setting == "TEST_LAST_NAME":
        settings["TEST_FIRST_NAME"] = "Jane"
    assert contact_problems(contact_from_settings(settings)) != []


def test_unsafe_contact_stops_the_run_before_any_browser(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TEST_EMAIL", "real.person@gmail.com")
    monkeypatch.setattr("autolead.runner.open_browser", lambda *a: pytest.fail("browser opened"))
    code = main(["http://127.0.0.1:1/", "--authorize", "127.0.0.1:1"])
    output = capsys.readouterr().out
    assert code == 3
    assert json.loads(output)["reason"] == "unsafe_contact_details: TEST_EMAIL"
    assert "real.person" not in output


# --- Ledger ------------------------------------------------------------------

START, DESTINATION = "http://127.0.0.1:5055/shop/", "http://127.0.0.1:5055/shop/send"


def keys(session="default", email="a@example.com", start=START, destination=DESTINATION):
    return ledger.duplicate_keys(session, email, start, destination)


def test_same_inquiry_is_refused_even_after_restart(tmp_path):
    path = tmp_path / "ledger.db"
    first = Trace().execution_id
    ledger.Ledger(path).reserve(keys(), first, "default")
    with pytest.raises(ledger.Duplicate) as refused:
        ledger.Ledger(path).reserve(keys(), Trace().execution_id, "default")
    assert (refused.value.previous_state, refused.value.previous_execution_id) == (
        "reserved", first)


@pytest.mark.parametrize("state", ["confirmed", "unconfirmed"])
def test_finished_submissions_stay_refused(tmp_path, state):
    book = ledger.Ledger(tmp_path / "ledger.db")
    book.reserve(keys(), "one", "default")
    book.finish("one", state)
    with pytest.raises(ledger.Duplicate) as refused:
        book.reserve(keys(), "two", "default")
    assert refused.value.previous_state == state


def test_released_reservation_can_be_used_again(tmp_path):
    book = ledger.Ledger(tmp_path / "ledger.db")
    book.reserve(keys(), "one", "default")
    book.release("one")
    book.reserve(keys(), "two", "default")


@pytest.mark.parametrize("same", [
    {"start": "http://localhost:5055/shop/"},
    {"start": "http://127.0.0.1:5055/shop?utm=1#x"},
    {"email": "A@Example.com "},
    {"destination": "http://127.0.0.1:5055/shop/other-car"},  # same dealership
    {"start": "http://127.0.0.1:5055/another-way-in"},  # same form address
])
def test_other_spellings_of_the_same_inquiry_are_refused(tmp_path, same):
    book = ledger.Ledger(tmp_path / "ledger.db")
    book.reserve(keys(), "one", "default")
    with pytest.raises(ledger.Duplicate):
        book.reserve(keys(**same), "two", "default")


@pytest.mark.parametrize("different", [
    {"session": "second-round"},
    {"email": "b@example.com"},
    {"start": "http://127.0.0.1:5055/b", "destination": "http://127.0.0.1:5055/b/send"},
])
def test_different_inquiries_are_allowed(tmp_path, different):
    book = ledger.Ledger(tmp_path / "ledger.db")
    book.reserve(keys(), "one", "default")
    book.reserve(keys(**different), "two", "default")


def test_only_one_of_many_simultaneous_reservations_wins(tmp_path):
    path = tmp_path / "ledger.db"
    results = []
    barrier = threading.Barrier(12)

    def attempt(number):
        barrier.wait()
        try:
            ledger.Ledger(path).reserve(keys(), f"run{number}", "default")
            results.append("won")
        except ledger.Duplicate:
            results.append("refused")

    threads = [threading.Thread(target=attempt, args=(n,)) for n in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(results) == ["refused"] * 11 + ["won"]


def test_ledger_stores_no_contact_details(tmp_path):
    path = tmp_path / "ledger.db"
    ledger.Ledger(path).reserve(keys(email=SYNTHETIC_CONTACT.email), "one", "default")
    data = path.read_bytes()
    assert SYNTHETIC_CONTACT.email.encode() not in data and b"127.0.0.1" not in data


def damaged(tmp_path):
    path = tmp_path / "ledger.db"
    path.write_bytes(b"this is not a database" * 100)
    return path


def wrong_layout(tmp_path):
    path = tmp_path / "ledger.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE submissions (something TEXT)")
    connection.close()
    return path


def a_folder(tmp_path):
    return tmp_path


@pytest.mark.parametrize("broken", [damaged, wrong_layout, a_folder])
def test_unusable_ledger_refuses_everything(tmp_path, broken):
    book = ledger.Ledger(broken(tmp_path))
    with pytest.raises(Blocked, match="ledger_unavailable"):
        book.reserve(keys(), "one", "default")


def test_dashboard_never_presents_an_acknowledgment_as_proof():
    submission = {"attempts": 1, "requests_transmitted": 1, "http_response_received": True,
                  "confirmation": {}}
    facts = dict(dashboard.delivery_facts(
        {"mode": "submit_local", "outcome": "CONFIRMED", "submission": submission}))
    assert facts["HTTP response received"] == "Yes"
    assert "its own claim" in facts["Site acknowledgment"]
    assert facts["Receipt verified by the receiver"].startswith("Not verified")


@pytest.mark.parametrize(("submission", "expected"), [
    ({"http_response_received": False, "confirmation": {"response_status": 200}}, False),
    ({"response_observed": True}, True),  # saved by Phase 8A
    ({"confirmation": {"response_status": 500}}, True),  # saved by Phase 7
    ({"confirmation": None}, False),
])
def test_older_reports_are_still_read(submission, expected):
    assert dashboard.response_received(submission) is expected
