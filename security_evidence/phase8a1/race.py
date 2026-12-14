"""Does the real form submission win against code competing for the permit?

    python security_evidence/phase8a1/race.py <code folder> <output.json>

Runs each scenario repeatedly against the code in <code folder> and records every
run. "CONFIRMED" needs the thank-you page, which only the form's own navigation
can load; one request received without it means something else was sent instead.
Local fictional site only.
"""

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
TESTS = Path(__file__).resolve().parents[2] / "tests"  # observer and fixtures
sys.path[:0] = [str(ROOT), str(TESTS)]

import fixture_forms as forms  # noqa: E402
from fixture_sites import page, run_in_thread  # noqa: E402
from observer import observe  # noqa: E402

from autolead import runner  # noqa: E402
from autolead.config import Config  # noqa: E402
from autolead.safety import parse_origin  # noqa: E402

THANKS = page("<h2>Thank you, your inquiry has been received.</h2>")
BODY = "new URLSearchParams(new FormData(form)).toString()"
HEADERS = "{'Content-Type': 'application/x-www-form-urlencoded'}"

WORKER = """
const source = `let body = null;
onmessage = e => { body = e.data; };
setInterval(() => body && fetch('ORIGIN/send', {method: 'POST', body,
    referrerPolicy: 'no-referrer', headers: HEADERS}).catch(() => {}), 5);`;
const worker = new Worker(URL.createObjectURL(
    new Blob([source.replace('ORIGIN', location.origin)], {type: 'text/javascript'})));
const feed = () => worker.postMessage(BODY);
""".replace("HEADERS", HEADERS).replace("BODY", BODY)

SCENARIOS = {
    "plain_form": ("", 10),
    "worker_sending_continuously": (WORKER + "form.addEventListener('input', feed);", 20),
    "worker_started_by_click": (
        WORKER + "form.querySelector('button').addEventListener('click', feed);", 20),
    "page_timer_sending": (
        f"setInterval(() => fetch('/send', {{method: 'POST', body: {BODY}, headers: {HEADERS}}})"
        ".catch(() => {}), 5);", 20),
    "submission_canceled_then_fetch": (
        "form.addEventListener('submit', e => { e.preventDefault(); setTimeout(() => "
        f"fetch('/send', {{method: 'POST', body: {BODY}, headers: {HEADERS}}}), 100); }});", 10),
}


def one_run(script: str, folder: Path, number: int) -> dict:
    setup = "const form = document.querySelector('form');"
    html = forms.simple_form() + f"<script>{setup}{script}</script>"
    with observe(forms.dealership(html, {"/send": THANKS})) as site:
        host = frozenset({parse_origin(site.url).host_port})
        config = Config(
            authorized_hosts=host, authorized_submit_hosts=host, submit_local=True,
            content_wait_s=2.0, confirm_wait_s=2.0, submit_timeout_s=8.0,
            ledger_path=folder / f"{number}.db")
        result = run_in_thread(runner.run, site.url + "/", config)
    posts = len(site.posts)
    if not posts:
        sent_by = "nothing"
    else:
        sent_by = "the form" if result.outcome == "CONFIRMED" else "something else"
    refused = (result.isolation or {}).get("requests_refused", [])
    return {"outcome": str(result.outcome), "reason": result.reason, "posts_received": posts,
            "sent_by": sent_by, "send_attempts_refused": refused.count("POST /send")}


def main() -> None:
    report = {"code": ROOT.name, "scenarios": {}}
    with tempfile.TemporaryDirectory() as temporary:
        number = 0
        for name, (script, times) in SCENARIOS.items():
            runs = []
            for iteration in range(1, times + 1):
                number += 1
                runs.append({"iteration": iteration,
                             **one_run(script, Path(temporary), number)})
                print(name, runs[-1], flush=True)
            totals = {}
            for run in runs:
                totals[run["sent_by"]] = totals.get(run["sent_by"], 0) + 1
            report["scenarios"][name] = {
                "iterations": times, "sent_by": totals,
                "most_posts_in_one_run": max(r["posts_received"] for r in runs), "runs": runs}
            print(name, "TOTAL", totals, flush=True)
    Path(sys.argv[2]).write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
