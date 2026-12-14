"""Integration: reports produced by real runs, and the dashboard in a real browser."""

import csv
import io
import json
from dataclasses import fields

import pytest
from fixture_sites import run_in_thread
from playwright.sync_api import sync_playwright

from autolead import cli, runner
from autolead.models import SYNTHETIC_CONTACT, RunResult
from autolead.report import ReportFolder, load_records

CONTACT_VALUES = (SYNTHETIC_CONTACT.email, SYNTHETIC_CONTACT.phone, SYNTHETIC_CONTACT.message,
                  SYNTHETIC_CONTACT.full_name)


@pytest.fixture
def site(live_url, monkeypatch, tmp_path, capsys):
    """Run the real command line against the simulator, saving reports."""
    monkeypatch.chdir(tmp_path)  # ignore any local .env
    for name in ("AUTHORIZED_HOSTS", "AUTHORIZED_SUBMIT_HOSTS", "TEST_EMAIL", "TEST_PHONE",
                 "TEST_MESSAGE", "TEST_FIRST_NAME", "TEST_LAST_NAME"):
        monkeypatch.delenv(name, raising=False)
    host_port = live_url.removeprefix("http://")

    class Site:
        reports = tmp_path / "reports"

        def run(self, scenario, *flags, authorize=True, report=True):
            argv = [f"{live_url}/d/{scenario}/"]
            if authorize:
                argv += ["--authorize", host_port]
            if "--submit-local" in flags:
                argv += ["--authorize-submit", host_port]
            if report:
                argv += ["--report-dir", str(self.reports)]
            code = run_in_thread(cli.main, [*argv, *flags])
            captured = capsys.readouterr()
            return code, json.loads(captured.out), captured.err

        def records(self):
            return load_records(ReportFolder(self.reports))[0]

        def all_text(self):
            return "\n".join(
                p.read_text(encoding="utf-8", errors="replace")
                for p in self.reports.rglob("*") if p.is_file() and p.suffix != ".png")

    return Site()


def log_lines(site, record):
    text = (site.reports / record["artifacts"]["log"]).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def test_submission_report(site, leads):
    code, output, errors = site.run("standard", "--submit-local")
    assert code == 0 and "Dashboard:" in errors
    [record] = site.records()
    assert record["outcome"] == "CONFIRMED" and record["exit_code"] == 0
    assert record["failure"] is None
    assert record["submission"]["attempts"] == 1
    assert record["submission"]["requests_transmitted"] == len(leads) == 1
    assert record["submission"]["confirmation"]["reference"] == leads[0]["reference"]
    assert record["duplicate_protection"]["status"] == "confirmed"
    assert record["discovery"]["vehicle_title"] and record["form"]["field_mapping"]
    assert [s["name"] for s in record["stages"]] == [
        "authorization", "inventory_discovery", "vehicle_selection", "form_detection",
        "field_mapping", "eligibility_check", "network_lock", "form_filling",
        "submission_verification", "duplicate_check", "submission", "confirmation",
    ]
    assert all(s["status"] == "completed" and s["duration_s"] >= 0 for s in record["stages"])
    assert record["duration_s"] > 0


def test_log_explains_the_choices(site):
    site.run("standard", "--submit-local")
    [record] = site.records()
    lines = log_lines(site, record)
    assert {line["execution_id"] for line in lines} == {record["execution_id"]}
    events = {line["event"]: line for line in lines}
    assert events["inventory_candidates"]["details"]["candidates"][0]["score"] > 0
    for name in ("inventory_selected", "vehicle_selected", "inquiry_form_selected"):
        assert events[name]["details"]["why"]
    assert events["run_finished"]["details"]["outcome"] == "CONFIRMED"


def test_no_contact_details_in_any_file(site, separate_ledger):
    site.run("standard", "--submit-local")
    site.run("dropdown", "--form-test")
    text = site.all_text()
    for value in CONTACT_VALUES:
        assert value.lower() not in text.lower()
    assert SYNTHETIC_CONTACT.email.encode() not in separate_ledger.read_bytes()


def test_configured_contact_is_used_but_not_saved(site, leads, monkeypatch):
    monkeypatch.setenv("TEST_EMAIL", "robin.qa@shop.test")
    monkeypatch.setenv("TEST_PHONE", "312-555-0142")
    code, _, _ = site.run("standard", "--submit-local")
    assert code == 0
    assert {"robin.qa@shop.test", "312-555-0142"} <= set(leads[0]["fields"].values())
    assert site.records()[0]["contact_source"] == "configured"
    assert "robin.qa" not in site.all_text() and "555-0142" not in site.all_text()


def test_command_output_is_unchanged_by_reporting(site):
    _, with_report, _ = site.run("standard")
    _, without_report, errors = site.run("standard", report=False)
    expected = [f.name for f in fields(RunResult)]
    assert list(with_report) == list(without_report) == expected
    assert errors == ""


@pytest.mark.parametrize(("scenario", "flags", "authorize", "outcome", "category", "last_stage"), [
    ("standard", [], False, "BLOCKED", "authorization", "authorization"),
    ("no-inventory", [], True, "NOT_FOUND", "discovery", "inventory_discovery"),
    ("captcha", ["--submit-local"], True, "BLOCKED", "bot_protection", None),
    ("required-fields", ["--submit-local"], True, "CONSENT_REQUIRED", "consent",
     "eligibility_check"),
], ids=["unauthorized", "no_inventory", "captcha", "consent"])
def test_runs_that_stop_early_are_still_reported(
    site, leads, scenario, flags, authorize, outcome, category, last_stage
):
    site.run(scenario, *flags, authorize=authorize)
    [record] = site.records()
    assert record["outcome"] == outcome
    assert record["failure"]["category"] == category
    assert record["failure"]["diagnostic"]
    assert record["stages"][-1]["status"] == "stopped"
    if last_stage:
        assert record["stages"][-1]["name"] == last_stage
    assert record["submission"]["requests_transmitted"] == 0 and leads == []


def test_unexpected_crash_is_still_reported(site, monkeypatch):
    def explode(*args):
        raise RuntimeError("secret detail test.lead@example.com")

    monkeypatch.setattr(runner, "find_inventory", explode)
    code, _, _ = site.run("standard")
    [record] = site.records()
    assert code == 4 and record["failure"]["category"] == "internal_error"
    assert record["stages"][-1] == record["stages"][-1] | {
        "name": "inventory_discovery", "status": "failed", "reason": "RuntimeError"}
    assert "secret detail" not in site.all_text()


def test_screenshot_only_when_asked(site):
    site.run("standard")
    assert list((site.reports / "screenshots").iterdir()) == []
    site.run("standard", "--screenshots", "--submit-local")
    [picture] = (site.reports / "screenshots").iterdir()
    assert picture.read_bytes().startswith(b"\x89PNG")
    assert site.records()[-1]["artifacts"]["screenshot"] == f"screenshots/{picture.name}"
    assert not list(site.reports.rglob("*.zip"))  # no traces are ever kept


def test_screenshot_is_taken_before_anything_is_typed(site, monkeypatch):
    order = []
    original_shot, original_fill = runner.take_screenshot, runner.fill_form
    monkeypatch.setattr(runner, "take_screenshot",
                        lambda *a: (order.append("screenshot"), original_shot(*a))[1])
    monkeypatch.setattr(runner, "fill_form",
                        lambda *a: (order.append("fill"), original_fill(*a))[1])
    site.run("standard", "--screenshots", "--submit-local")
    assert order == ["screenshot", "fill"]


def test_unusable_report_folder_stops_before_sending(site, leads):
    site.reports.mkdir()
    (site.reports / "my-file.txt").write_text("keep")
    with pytest.raises(SystemExit) as stop:
        site.run("standard", "--submit-local")
    assert stop.value.code == 2 and leads == []


def test_screenshots_need_a_report_folder(site):
    with pytest.raises(SystemExit) as stop:
        site.run("standard", "--screenshots", report=False)
    assert stop.value.code == 2


def test_failure_to_save_does_not_change_the_result(site, leads, monkeypatch):
    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(cli, "write_execution", fail)
    code, output, errors = site.run("standard", "--submit-local")
    assert code == 0 and output["outcome"] == "CONFIRMED" and len(leads) == 1
    assert "WARNING: the report could not be saved" in errors


def test_totals_match_the_simulator(site, leads):
    for scenario in ("standard", "unconfirmed", "server-error", "validation-error"):
        site.run(scenario, "--submit-local")
    site.run("standard", "--submit-local")  # refused as a duplicate
    site.run("standard")
    records = site.records()
    submissions = [r for r in records if r["mode"] == "submit_local"]
    assert len(records) == 6 and len(submissions) == 5
    assert sum(r["submission"]["requests_transmitted"] for r in records) == 4
    confirmed = [r for r in submissions if r["outcome"] == "CONFIRMED"]
    assert len(confirmed) == 1
    assert len(leads) == 2  # the confirmed one, and the saved-but-unconfirmed one
    rows = list(csv.DictReader(io.StringIO(
        (site.reports / "executions.csv").read_text(encoding="utf-8-sig"))))
    assert [r["execution_id"] for r in rows] == [r["execution_id"] for r in records]


def test_dashboard_in_a_browser(site):
    site.run("standard", "--submit-local")
    site.run("standard", "--form-test")
    site.run("no-inventory")
    page_url = (site.reports / "dashboard.html").as_uri()

    def work():
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 360, "height": 800})
            problems, requests = [], []
            page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda error: problems.append(str(error)))
            page.on("request", lambda request: requests.append(request.url))
            page.goto(page_url)
            seen = {"all": (page.locator(".run:visible").count(),
                            page.locator(".view:visible").count())}
            for mode in ("discovery", "form_test", "submit_local"):
                page.select_option("#mode", mode)
                seen[mode] = (page.locator(".run:visible").count(),
                              page.locator(".view:visible").count())
            heading = page.locator(".view:visible h2").first.inner_text()
            page.locator(".run:visible summary").click()
            details = page.locator(".run:visible").inner_text()
            overflow = page.evaluate(
                "document.documentElement.scrollWidth - document.documentElement.clientWidth")
            browser.close()
            return seen, heading, details, overflow, problems, requests

    seen, heading, details, overflow, problems, requests = run_in_thread(work)
    assert seen == {"all": (3, 1), "discovery": (1, 1), "form_test": (1, 1),
                    "submit_local": (1, 1)}
    assert heading == "Local submission"
    assert "Reference shown by the page" in details and "Duplicate check" in details
    assert overflow <= 0  # fits a phone screen
    assert problems == []  # including no blocked-by-policy errors
    assert requests == [page_url]  # nothing else is loaded


def test_search_filters_details_and_export(site):
    site.run("standard", "--submit-local")
    site.run("unconfirmed", "--submit-local")
    site.run("captcha", "--submit-local")
    site.run("no-inventory")
    page_url = (site.reports / "dashboard.html").as_uri()
    full_csv = (site.reports / "executions.csv").read_text(encoding="utf-8-sig")
    records = site.records()

    def work():
        seen = {}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 900},
                                    accept_downloads=True)
            problems = []
            page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda error: problems.append(str(error)))
            page.goto(page_url)
            runs = page.locator(".run:visible")

            def export():
                with page.expect_download() as download:
                    page.click("#export")
                return download.value.path().read_text(encoding="utf-8-sig")

            seen["all"] = (runs.count(), export())
            page.fill("#search", "captcha")
            seen["search"] = (runs.count(), page.inner_text("#shown"), export())
            page.fill("#search", "LOCAL submission unconfirmed")  # every word must match
            seen["two_words"] = runs.count()
            page.fill("#search", "nothing matches this")
            seen["none"] = (runs.count(), page.is_visible("#empty"), page.is_disabled("#export"))
            page.fill("#search", "")
            page.select_option("#result", "safety_stop")
            seen["safety"] = (runs.count(), runs.first.inner_text())
            page.select_option("#result", "all")
            page.select_option("#mode", "discovery")
            seen["mode"] = (runs.count(), page.inner_text("#total"))
            page.select_option("#mode", "all")

            first = page.locator(".run", has_text=records[0]["execution_id"])
            body = first.locator(".body")
            seen["closed"] = body.is_visible()
            first.locator("summary").focus()
            page.keyboard.press("Enter")  # opens without a mouse
            seen["open"] = (body.is_visible(), first.locator(".timeline li").count())
            first.locator("summary").click()
            seen["closed_again"] = body.is_visible()

            with page.expect_download() as download:
                page.get_by_role("link", name="Download all (CSV)").click()
            seen["download_all"] = download.value.path().read_text(encoding="utf-8-sig")

            seen["overflow"] = []
            for width in (1280, 768, 390, 320):
                page.set_viewport_size({"width": width, "height": 800})
                page.locator(".run summary").first.click()
                seen["overflow"].append(page.evaluate(
                    "document.documentElement.scrollWidth - document.documentElement.clientWidth"))
            browser.close()
        seen["problems"] = problems
        return seen

    seen = run_in_thread(work)
    rows = lambda text: list(csv.DictReader(io.StringIO(text)))  # noqa: E731
    everything = rows(full_csv)

    count, exported = seen["all"]
    assert count == 4
    assert sorted(rows(exported), key=lambda r: r["execution_id"]) == sorted(
        everything, key=lambda r: r["execution_id"])
    count, shown, exported = seen["search"]
    assert (count, shown) == (1, "1")
    assert [r["reason"] for r in rows(exported)] == ["captcha"]
    assert seen["two_words"] == 1
    assert seen["none"] == (0, True, True)
    assert seen["safety"][0] == 1 and "BLOCKED" in seen["safety"][1]
    assert seen["mode"] == (1, "1")
    assert seen["closed"] is False and seen["closed_again"] is False
    assert seen["open"] == (True, len(records[0]["stages"]))
    assert rows(seen["download_all"]) == everything
    assert max(seen["overflow"]) <= 0, seen["overflow"]
    assert seen["problems"] == []
