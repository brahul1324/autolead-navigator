"""Build a read-only HTML dashboard from the report files.

    python -m autolead.dashboard reports

One self-contained file: no server, no downloads, and nothing on it can start a
run. Every figure is calculated here from the reports; the small script in the
page only shows, hides and exports them. All report text is escaped.

Optional expected results: put expectations.json in the report folder,
    {"<execution id>": "CONFIRMED", "<execution id>": "CONSENT_REQUIRED"}
and the dashboard shows how many of those runs ended as expected. Without that
file no pass rate is shown, because there is nothing to compare against.
"""

import argparse
import base64
import hashlib
import json
import statistics
import sys
from collections import Counter
from html import escape
from pathlib import Path

from autolead.dashboard_assets import CSS, SCRIPT
from autolead.models import Outcome
from autolead.report import (
    DIAGNOSTICS,
    SUCCESS_OUTCOMES,
    ReportError,
    ReportFolder,
    atomic_write,
    csv_bytes,
    load_records,
)
from autolead.trace import EXECUTION_ID, utc_now

SIMULATED = "local-simulated"
MAX_DURATION_BARS = 40

MODES = {
    "discovery": "Discovery only",
    "form_test": "Offline form test",
    "submit_local": "Local submission",
}

# How a run ended, from a reader's point of view: (label, meaning).
GROUPS = {
    "success": ("Successful", "The run reached its goal. For a submission: the site SAID "
                "it received the inquiry."),
    "safety_stop": ("Safety stop", "The tool stopped on purpose. This is expected behaviour."),
    "uncertain": ("Needs checking", "Sent, but the result is unknown. Do not resend."),
    "not_completed": ("Not completed", "The site did not offer or accept what was needed."),
    "error": ("Unexpected failure", "Something broke. This needs investigating."),
}
SAFETY_CATEGORIES = {
    "authorization", "bot_protection", "configuration", "consent", "duplicate_protection",
    "safety_block",
}
ERROR_CATEGORIES = {"connectivity", "internal_error", "ledger"}

# CSS colour name for each group.
COLOURS = {"success": "success", "safety_stop": "safety", "uncertain": "uncertain",
           "not_completed": "incomplete", "error": "error"}
KPI_LABELS = {"success": "successful", "safety_stop": "safety stops (by design)",
              "uncertain": "need checking", "not_completed": "not completed",
              "error": "unexpected failures"}

# Status is shown with a symbol and the word, never by colour alone.
SYMBOLS = {
    "CONFIRMED": "✓", "VEHICLE_FOUND": "✓", "FORM_READY": "✓",
    "SUBMISSION_UNCONFIRMED": "?", "CONSENT_REQUIRED": "!", "NOT_FOUND": "–",
    "VALIDATION_FAILED": "✕", "BLOCKED": "■", "ERROR": "✕",
}

LOGO = """<svg viewBox="0 0 40 40" aria-hidden="true">
<rect width="40" height="40" rx="10" fill="#2563eb"/>
<path d="M20 8 31 31 20 25.5 9 31Z" fill="#ffffff"/></svg>"""


# --- Figures -----------------------------------------------------------------


def ratio(part: int, whole: int) -> str:
    """Always show what a percentage is out of."""
    if not whole:
        return "no runs"
    return f"{part} of {whole} ({round(100 * part / whole)}%)"


def result_group(record: dict) -> str:
    """Tell deliberate safety stops apart from real failures."""
    outcome = record["outcome"]
    category = (record.get("failure") or {}).get("category")
    if outcome in SUCCESS_OUTCOMES:
        return "success"
    if outcome == Outcome.SUBMISSION_UNCONFIRMED:
        return "uncertain"
    if category in ERROR_CATEGORIES or outcome == Outcome.ERROR:
        return "error"
    if outcome == Outcome.CONSENT_REQUIRED or category in SAFETY_CATEGORIES:
        return "safety_stop"
    return "not_completed"


def response_received(submission: dict) -> bool:
    """Did any HTTP answer arrive? Also reads reports saved by earlier versions."""
    for key in ("http_response_received", "response_observed"):
        if key in submission:
            return bool(submission[key])
    return bool((submission.get("confirmation") or {}).get("response_status"))


def durations(records: list[dict]) -> dict | None:
    times = [r["duration_s"] for r in records]
    if not times:
        return None
    return {
        "runs": len(times), "fastest": min(times), "median": round(statistics.median(times), 2),
        "average": round(statistics.fmean(times), 2), "slowest": max(times),
    }


def stage_times(records: list[dict]) -> list[tuple[str, float, int]]:
    """(stage, average seconds, how many runs reached it), in the order they happen."""
    times: dict[str, list[float]] = {}
    for record in records:
        for stage in record["stages"]:
            seconds = stage.get("duration_s")
            if isinstance(seconds, (int, float)):
                times.setdefault(str(stage.get("name")), []).append(seconds)
    return [(name, round(statistics.fmean(v), 2), len(v)) for name, v in times.items()]


def metrics(records: list[dict]) -> dict:
    """Counts for one set of runs. Each mode is measured only against itself."""
    by_mode = {mode: [r for r in records if r["mode"] == mode] for mode in MODES}
    submit = by_mode["submit_local"]

    def count(rows, outcome):
        return sum(r["outcome"] == outcome for r in rows)

    sent = [r for r in submit if r["submission"]["requests_transmitted"]]
    categories = Counter(
        r["failure"]["category"] for r in records if isinstance(r.get("failure"), dict))
    return {
        "total": len(records),
        "outcomes": Counter(r["outcome"] for r in records),
        "groups": Counter(result_group(r) for r in records),
        "failures": categories,
        "durations": {mode: durations(rows) for mode, rows in by_mode.items()},
        "stage_times": stage_times(records),
        "discovery": {
            "runs": len(by_mode["discovery"]),
            "vehicle_found": count(by_mode["discovery"], "VEHICLE_FOUND"),
        },
        "form_test": {
            "runs": len(by_mode["form_test"]),
            "form_ready": count(by_mode["form_test"], "FORM_READY"),
            "consent_required": count(by_mode["form_test"], "CONSENT_REQUIRED"),
        },
        "submit_local": {
            "runs": len(submit),
            "attempts": sum(r["submission"]["attempts"] for r in submit),
            "requests_transmitted": sum(r["submission"]["requests_transmitted"] for r in submit),
            "runs_that_sent": len(sent),
            "responses": sum(response_received(r["submission"]) for r in sent),
            "confirmed": count(submit, "CONFIRMED"),
            "unconfirmed": count(submit, "SUBMISSION_UNCONFIRMED"),
        },
        "safety": {
            "Stopped by bot protection": categories["bot_protection"],
            "Stopped for consent": categories["consent"],
            "Refused by an authorization check": categories["authorization"],
            "Repeat submissions refused by the ledger": categories["duplicate_protection"],
            "Repeat requests blocked within a run": sum(
                r["duplicate_protection"].get("repeat_requests_blocked", 0) for r in records),
            "Requests refused during data entry (includes own check)": sum(
                r["safety"].get("requests_refused_while_locked", 0) for r in records),
            "Self-submissions by pages prevented": sum(
                r["safety"].get("self_submissions_prevented", 0) for r in records),
        },
    }


def load_expectations(folder: ReportFolder) -> tuple[dict[str, str], bool]:
    """Read expectations.json if there is one. Also says whether any of it was unusable."""
    path = folder.path("expectations.json")
    if not path.is_file():
        return {}, False
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        items = data.items()
    except (OSError, ValueError, AttributeError):
        return {}, True
    outcomes = {str(o) for o in Outcome}
    usable = {
        key: value for key, value in items
        if EXECUTION_ID.fullmatch(key) and isinstance(value, str) and value in outcomes
    }
    return usable, len(usable) != len(data)


def pass_rate(records: list[dict], expectations: dict[str, str]) -> dict | None:
    """Compare only runs that have an explicit expectation. None if there are none."""
    checked = [r for r in records if r["execution_id"] in expectations]
    if not checked:
        return None
    mismatches = [
        (r["execution_id"], expectations[r["execution_id"]], r["outcome"])
        for r in checked if r["outcome"] != expectations[r["execution_id"]]
    ]
    return {"checked": len(checked), "matched": len(checked) - len(mismatches),
            "without_expectation": len(records) - len(checked), "mismatches": mismatches}


# --- HTML building blocks ----------------------------------------------------


def e(value) -> str:
    return escape("" if value is None else str(value), quote=True)


def words(code) -> str:
    """'duplicate_check' -> 'Duplicate check'."""
    text = str(code or "").replace("_", " ")
    return text[:1].upper() + text[1:]


def when(timestamp) -> str:
    return f"{str(timestamp)[:19].replace('T', ' ')} UTC" if timestamp else ""


def table(headings: list[str], rows: list[list[str]], label: str) -> str:
    """Cells must already be safe HTML."""
    head = "".join(f'<th scope="col">{e(h)}</th>' for h in headings)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return (f'<div class="scroll" role="region" aria-label="{e(label)}" tabindex="0">'
            f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>")


def panel(title: str, content: str, note: str = "") -> str:
    note = f'<p class="muted">{e(note)}</p>' if note else ""
    return f'<div class="panel"><h2>{e(title)}</h2>{note}{content}</div>'


def badge(outcome: str, group: str) -> str:
    symbol = SYMBOLS.get(outcome, "?")
    return (f'<span class="badge"><span class="dot {group}" aria-hidden="true">{symbol}</span>'
            f"{e(outcome)}</span>")


def tile(value, label: str, accent: str = "") -> str:
    return f'<div class="tile {accent}"><b>{e(value)}</b><span>{e(label)}</span></div>'


def bar_rows(rows: list[tuple[str, float, str]]) -> str:
    """Horizontal bars: (label, size, text shown at the end)."""
    largest = max((size for _, size, _ in rows), default=0) or 1
    return "".join(
        f'<div class="hbar"><span title="{e(label)}">{e(label)}</span>'
        f'<span class="track"><div class="fill" style="width:{100 * size / largest:.1f}%">'
        f"</div></span><b>{e(text)}</b></div>"
        for label, size, text in rows
    )


def donut(groups: Counter) -> str:
    """Ring chart of result groups, with a legend that carries every number."""
    total = sum(groups.values())
    segments, legend, start = [], [], 0.0
    present = [g for g in GROUPS if groups[g]]
    for group in GROUPS:
        number = groups[group]
        label = GROUPS[group][0]
        legend.append(f'<li title="{e(GROUPS[group][1])}"><span class="key {group}"></span>'
                      f"{label}<b>{number}</b></li>")
        if not number:
            continue
        share = 100 * number / total
        visible = share - 0.8 if len(present) > 1 else share  # a thin gap between parts
        segments.append(
            f'<circle cx="21" cy="21" r="15.915" fill="none" stroke-width="6" '
            f'style="stroke:var(--{COLOURS[group]})" '
            f'stroke-dasharray="{max(visible, 0.3):.2f} {100 - max(visible, 0.3):.2f}" '
            f'stroke-dashoffset="{25 - start:.2f}"><title>{label}: {number} of {total}</title>'
            "</circle>"
        )
        start += share
    summary = ", ".join(f"{GROUPS[g][0]} {groups[g]}" for g in present)
    return (
        f'<div class="donut"><svg viewBox="0 0 42 42" role="img" '
        f'aria-label="Result distribution of {total} runs: {e(summary)}">{"".join(segments)}'
        f'<text x="21" y="22" text-anchor="middle" font-size="8">{total}</text>'
        f'<text x="21" y="27" text-anchor="middle" font-size="3">runs</text></svg>'
        f'<ul class="legend">{"".join(legend)}</ul></div>'
    )


def duration_chart(records: list[dict]) -> str:
    """One column per run, oldest first."""
    latest = records[-MAX_DURATION_BARS:]
    longest = max(r["duration_s"] for r in latest) or 1
    columns = "".join(
        f'<div class="col {result_group(r)}" style="height:{100 * r["duration_s"] / longest:.1f}%" '
        f'title="{e(r["outcome"])}, {e(MODES[r["mode"]])}, {e(r["duration_s"])} s"></div>'
        for r in latest
    )
    return (
        f'<div class="columns" role="img" aria-label="Duration of {len(latest)} runs; the '
        f'longest took {e(longest)} seconds. Exact values are in the execution history.">'
        f"{columns}</div>"
        f'<div class="axis"><span>oldest</span><span>tallest = {e(longest)} s</span>'
        "<span>newest</span></div>"
    )


# --- Page sections -----------------------------------------------------------


def mode_summary(figures: dict, mode: str, simulated: bool = True) -> str:
    data = figures[mode]
    if mode == "discovery":
        tiles = [tile(data["runs"], "discovery runs"),
                 tile(ratio(data["vehicle_found"], data["runs"]), "found a new vehicle")]
        note = "Nothing is typed or sent in this mode."
    elif mode == "form_test":
        tiles = [tile(data["runs"], "form test runs"),
                 tile(ratio(data["form_ready"], data["runs"]), "form filled offline"),
                 tile(data["consent_required"], "needed consent")]
        note = "Nothing is sent in this mode, so these are not inquiries."
    else:
        kind = "simulated " if simulated else ""
        tiles = [
            tile(data["runs"], "submission runs"),
            tile(data["attempts"], "submit button clicks"),
            tile(data["requests_transmitted"], "transmissions attempted"),
            tile(data["responses"], "HTTP responses received"),
            tile(data["confirmed"], f"{kind}inquiries the site acknowledged"),
            tile(data["unconfirmed"], "unconfirmed (may have arrived)"),
            tile(ratio(data["confirmed"], data["runs"]), "acknowledged, of all submission runs"),
            tile(ratio(data["confirmed"], data["runs_that_sent"]),
                 "acknowledged, of runs that attempted to send"),
        ]
        note = ("Acknowledged (CONFIRMED) means the website showed a new success message. That "
                "is the site's own claim: this tool cannot verify that anything was saved. "
                + ("Simulated submissions are not real dealership submissions." if simulated
                   else "Check the environment before reading these as real results."))
    return panel(MODES[mode], f'<div class="tiles">{"".join(tiles)}</div>', note)


def expectation_panel(rate: dict) -> str:
    tiles = tile(ratio(rate["matched"], rate["checked"]), "ended as expected")
    if rate["without_expectation"]:
        tiles += tile(rate["without_expectation"], "runs with no expectation (not counted)")
    content = f'<div class="tiles">{tiles}</div>'
    if rate["mismatches"]:
        content += table(
            ["Execution ID", "Expected", "Actual"],
            [[e(i), e(expected), e(actual)] for i, expected, actual in rate["mismatches"]],
            "Runs that did not end as expected",
        )
    return panel("Expected outcomes", content, "Compared with expectations.json.")


def view(
    records: list[dict], environment: str, mode: str, expectations: dict | None = None
) -> str:
    """Everything above the run list, for one environment and one mode filter."""
    chosen = [r for r in records if r["environment"] == environment
              and (mode == "all" or r["mode"] == mode)]
    figures = metrics(chosen)
    modes = list(MODES) if mode == "all" else [mode]
    kpis = tile(figures["total"], "executions in this view") + "".join(
        tile(figures["groups"][g], KPI_LABELS[g], g) for g in GROUPS)
    parts = [f'<div class="kpis">{kpis}</div>']
    rate = pass_rate(chosen, expectations or {})
    if rate:
        parts.append(expectation_panel(rate))
    simulated = environment == SIMULATED
    if mode != "all":
        parts.append(mode_summary(figures, mode, simulated))
    else:
        # Submissions first; the two non-sending modes share one row.
        if figures["submit_local"]["runs"]:
            parts.append(mode_summary(figures, "submit_local", simulated))
        others = "".join(mode_summary(figures, m, simulated)
                         for m in ("discovery", "form_test") if figures[m]["runs"])
        if others:
            parts.append(f'<div class="grid">{others}</div>')

    if not chosen:
        parts.append("<p>No executions match this filter.</p>")
    else:
        total = figures["total"]
        outcomes = bar_rows([(name, n, str(n)) for name, n in figures["outcomes"].most_common()])
        parts.append(
            '<div class="grid">'
            + panel("Outcome distribution", donut(figures["groups"]),
                    f"All {total} runs in this view, by how they ended.")
            + panel("Outcomes", outcomes, "Number of runs for each exact outcome.")
            + "</div>"
        )
        stages = bar_rows([
            (words(name), average, f"{average} s ({count})")
            for name, average, count in figures["stage_times"]
        ])
        shown = min(total, MAX_DURATION_BARS)
        parts.append(
            '<div class="grid">'
            + panel("Run duration", duration_chart(chosen),
                    f"Latest {shown} of {total} runs. Colour shows how each ended.")
            + panel("Average time per stage", stages or "<p>No stages recorded.</p>",
                    "In brackets: the number of runs that reached the stage.")
            + "</div>"
        )
        timing = [
            [e(MODES[m]), str(d["runs"]), f"{d['fastest']} s", f"{d['median']} s",
             f"{d['average']} s", f"{d['slowest']} s"]
            for m in modes if (d := figures["durations"][m])
        ]
        parts.append(panel("Duration by mode", table(
            ["Mode", "Runs", "Fastest", "Median", "Average", "Slowest"], timing,
            "Duration by mode")))

        groups_by_category = {
            r["failure"]["category"]: result_group(r)
            for r in chosen if isinstance(r.get("failure"), dict)
        }
        failures = []
        for name, number in figures["failures"].most_common():
            group = groups_by_category[name]
            failures.append([
                f'<span class="badge"><span class="key {group}"></span>{e(words(name))}</span>'
                f'<br><span class="muted">{GROUPS[group][0]}</span>',
                str(number), e(DIAGNOSTICS.get(name, "")),
            ])
        parts.append(panel(
            "Why runs did not succeed",
            table(["Category", "Runs", "What to do"], failures, "Failure categories")
            if failures else "<p>Every run in this view succeeded.</p>",
        ))
        parts.append(panel("Safety protections", table(
            ["Protection", "Count"],
            [[e(k), str(v)] for k, v in figures["safety"].items()], "Safety protections")))
    return (f'<section class="view" data-env="{e(environment)}" data-mode="{e(mode)}" '
            f'aria-label="Summary" hidden>{"".join(parts)}</section>')


def csv_lines(record: dict) -> tuple[str, str]:
    """(header, row) exactly as in executions.csv, formula protection included."""
    header, row = csv_bytes([record]).decode("utf-8-sig", "replace").split("\r\n")[:2]
    return header, row


def delivery_facts(record: dict) -> list[tuple[str, str]]:
    """Four separate questions, never merged into one "it arrived"."""
    if record["mode"] != "submit_local":
        return []
    submission = record["submission"]
    attempted = bool(submission["requests_transmitted"])
    return [
        ("Submit clicks / transmissions attempted",
         f"{submission['attempts']} / {submission['requests_transmitted']}"),
        ("HTTP response received", "Yes" if response_received(submission) else "No"),
        ("Site acknowledgment",
         "The site showed a success message (its own claim)"
         if attempted and record["outcome"] == Outcome.CONFIRMED else "None"),
        ("Receipt verified by the receiver", "Not verified: this tool cannot check"),
    ]


def run_details(record: dict, folder: ReportFolder) -> str:
    execution_id = record["execution_id"]
    discovery, form = record["discovery"], record["form"]
    submission, protection = record["submission"], record["duplicate_protection"]
    confirmation = submission.get("confirmation") or {}
    failure = record.get("failure") or {}
    group = result_group(record)
    mode = record["mode"]
    title = discovery.get("vehicle_title") or record["target"].get("start_url")

    explanation = ""
    if failure:
        explanation = (
            f'<div class="explain {group}"><strong>{GROUPS[group][0]}: '
            f'{e(words(failure.get("category")))}.</strong> {e(failure.get("diagnostic"))}'
            f'<br><span class="muted">Reason code: {e(record.get("reason"))}</span></div>'
        )
    facts = [
        ("Execution ID", execution_id),
        ("Environment", record["environment"]),
        ("Started", when(record.get("started_at"))),
        ("Reason", record.get("reason")),
        ("Start page", record["target"].get("start_url")),
        ("Inventory page", discovery.get("inventory_url")),
        ("Vehicle", discovery.get("vehicle_title")),
        ("Vehicle page", discovery.get("vehicle_url")),
        ("Form", form.get("location")),
        *delivery_facts(record),
        ("Success message shown by the page",
         " ".join(confirmation.get("success_messages") or [])),
        ("Reference shown by the page", confirmation.get("reference")),
        ("Site error messages", " ".join(confirmation.get("error_messages") or [])),
        ("Duplicate protection", words(protection.get("status"))),
        ("Earlier run that blocked this one", protection.get("previous_execution_id")),
        ("Consent needed", ", ".join(form.get("consent_required") or [])),
    ]
    # Plain text only: a website's address is never turned into a link.
    body = explanation + "<dl>" + "".join(
        f"<dt>{e(label)}</dt><dd>{e(value)}</dd>" for label, value in facts if value) + "</dl>"

    steps = []
    for stage in record["stages"]:
        status = stage.get("status")
        css = status if status in ("completed", "stopped", "failed") else "failed"
        reason = f": {stage.get('reason')}" if stage.get("reason") else ""
        steps.append(
            f'<li class="{css}"><span>{e(words(stage.get("name")))}</span>'
            f'<span class="muted">{e(status)}{e(reason)}</span>'
            f'<span class="time">{e(stage.get("duration_s"))} s</span></li>'
        )
    if steps:
        body += f'<h3>Stage timeline</h3><ol class="timeline">{"".join(steps)}</ol>'
    fields = [
        [e(f.get("field")), e(f.get("role")), "yes" if f.get("required") else "no",
         e(f.get("action"))]
        for f in form.get("field_mapping") or []
    ]
    if fields:
        body += "<h3>Field mapping (no values are stored)</h3>" + table(
            ["Field", "Used as", "Required", "Action"], fields, "Field mapping")
    # Links are built from the checked execution ID, never from report contents.
    links = []
    for label, subfolder, suffix in (("JSON report", "executions", ".json"),
                                     ("Log", "logs", ".jsonl"),
                                     ("Screenshot (before typing)", "screenshots", ".png")):
        if folder.artifact(subfolder, execution_id, suffix).is_file():
            links.append(f'<a href="{subfolder}/{execution_id}{suffix}">{label}</a>')
    if links:
        body += f"<p>{' &middot; '.join(links)}</p>"

    searchable = " ".join(str(v) for v in (
        execution_id, record["outcome"], MODES[mode], GROUPS[group][0], title,
        record.get("reason"), failure.get("category"), record["target"].get("start_url"),
        discovery.get("vehicle_url"), confirmation.get("reference"),
    ) if v).lower()
    return (
        f'<details class="run" data-env="{e(record["environment"])}" data-mode="{e(mode)}" '
        f'data-group="{group}" data-search="{e(searchable)}" '
        f'data-csv="{e(csv_lines(record)[1])}">'
        f"<summary>{badge(record['outcome'], group)}"
        f'<span class="title">{e(title)}</span><span class="muted">{e(MODES[mode])}</span>'
        f'<span>{e(record["duration_s"])} s</span>'
        f'<span class="muted when">{e(when(record.get("started_at")))}</span></summary>'
        f'<div class="body">{body}</div></details>'
    )


def render(
    records: list[dict], unreadable: int, folder: ReportFolder,
    expectations: dict | None = None, expectations_problem: bool = False,
) -> str:
    environments = sorted({r["environment"] for r in records}) or [SIMULATED]
    views = "".join(
        view(records, environment, mode, expectations)
        for environment in environments for mode in ["all", *MODES]
    )
    runs = "".join(run_details(r, folder) for r in reversed(records))
    header = csv_bytes([]).decode("utf-8-sig").strip()
    env_options = "".join(f'<option value="{e(v)}">{e(v)}</option>' for v in environments)
    mode_options = '<option value="all">All modes</option>' + "".join(
        f'<option value="{m}">{label}</option>' for m, label in MODES.items())
    result_options = '<option value="all">All results</option>' + "".join(
        f'<option value="{g}">{label}</option>' for g, (label, _) in GROUPS.items())

    simulated_only = all(
        r["environment"] == SIMULATED and not r.get("real_dealership_submission")
        for r in records)
    if simulated_only:
        chip = "<strong>Simulated environment</strong> &middot; local-simulated"
        notice = ("Every run listed here used a website on this computer "
                  "(<strong>local-simulated</strong>). None is a real dealership submission.")
    else:
        chip = "<strong>Check the environment</strong> of each run"
        notice = ("These reports include an environment other than local-simulated. "
                  "Results are shown for one environment at a time.")
    warnings = ""
    if unreadable:
        warnings += (f'<div class="notice warn"><strong>{unreadable} report file(s) could not '
                     "be read and are not counted.</strong></div>")
    if expectations_problem:
        warnings += ('<div class="notice warn">Some or all of expectations.json could not be '
                     "used and was ignored.</div>")

    script_hash = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()
    policy = (
        "default-src 'none'; style-src 'unsafe-inline'; "
        f"script-src 'sha256-{script_hash}'; base-uri 'none'; form-action 'none'"
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AutoLead Navigator: execution report</title>
<style>{CSS}</style>
</head>
<body>
<header><div class="wrap">
<div class="brand">{LOGO}<div><h1>AutoLead Navigator</h1>
<p>Execution report &middot; built {e(when(utc_now()))} from {len(records)} report file(s)
&middot; read-only</p></div></div>
<span class="chip">{chip}</span>
<a class="button" href="executions.csv" download>Download all (CSV)</a>
</div></header>
<main class="wrap">
<div class="notice">{notice}</div>
{warnings}
<div class="toolbar">
<label>Environment<select id="env">{env_options}</select></label>
<label>Mode<select id="mode">{mode_options}</select></label>
</div>
<noscript><p>Turn on JavaScript to see the summaries.</p></noscript>
{views}
<div class="history-head">
<div><h2>Execution history</h2>
<p class="muted" aria-live="polite">Showing <span id="shown">{len(records)}</span> of
<span id="total">{len(records)}</span>. Select a run for details.</p></div>
<label>Search<input type="search" id="search" placeholder="Vehicle, outcome, reason, ID"
autocomplete="off"></label>
<label>Result<select id="result">{result_options}</select></label>
<button type="button" class="button" id="export"
 data-header="{e(header)}">Export shown (CSV)</button>
</div>
{runs}
<p id="empty" class="muted" hidden>No executions match.</p>
<footer>AutoLead Navigator. This page only displays saved reports; it cannot start a run
or send anything.</footer>
</main>
<script>{SCRIPT}</script>
</body>
</html>
"""


def rebuild(folder: ReportFolder) -> Path:
    """Rewrite executions.csv and dashboard.html from the JSON reports."""
    records, unreadable = load_records(folder)
    expectations, problem = load_expectations(folder)
    atomic_write(folder.path("executions.csv"), csv_bytes(records))
    path = folder.path("dashboard.html")
    page = render(records, unreadable, folder, expectations, problem)
    atomic_write(path, page.encode("utf-8", "replace"))
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="autolead.dashboard", description="Rebuild the dashboard from saved reports.")
    parser.add_argument("report_dir", help="the folder given to --report-dir")
    args = parser.parse_args(argv)
    folder = ReportFolder(args.report_dir)
    if not (folder.root / "executions").is_dir():
        print(f"No reports found in {folder.root}", file=sys.stderr)
        return 1
    try:
        folder.prepare()
        print(rebuild(folder))
    except (ReportError, OSError) as error:
        print(f"Could not build the dashboard: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
