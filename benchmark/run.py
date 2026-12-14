"""Run the benchmark against the real command line and check both sides.

    python -m benchmark.run --label final                    # the original benchmark
    python -m benchmark.run --label final --compat           # ... in compatibility mode
    python -m benchmark.run --label final --holdout --compat # the holdout benchmark

Starts every fictional dealership on this computer, runs `python -m autolead`
once per site, and compares the outcome with expectations.json and with what the
dealership actually received. Reports (and a dashboard with the expected pass
rate) go to reports/benchmark/<label>/<suite>; a summary is written to
benchmark/results/<label>.json.
"""

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

from benchmark import acceptance_sites, holdout_server, holdout_sites, safety_sites
from benchmark import server as original_server

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
FROZEN = ("expectations.json", "acceptance_sites.py", "safety_sites.py", "server.py")
HOLDOUT_FROZEN = ("holdout_expectations.json", "holdout_sites.py", "holdout_server.py")
SUITES = {"acceptance": acceptance_sites.SITES, "safety": safety_sites.SITES}
HOLDOUT_SUITES = {"acceptance": holdout_sites.SITES, "safety": holdout_sites.SAFETY}
RUN_LIMIT_S = 180


def fingerprint(files: tuple[str, ...] = FROZEN) -> dict[str, str]:
    """SHA-256 of the files that define a benchmark (line endings ignored)."""
    return {
        name: hashlib.sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for name in files
    }


def neighbour_handler(site, request):
    """The unauthorized second origin. It should never hear from anyone."""
    if request.path == "/widget":
        return original_server.page("Widget", safety_sites.inquiry_form())
    return original_server.not_found()


def run_tool(url: str, address: str, reports: Path, session: str, mode: str = "submit",
             flags: tuple[str, ...] = ()) -> dict:
    """One real command-line run. Returns the saved report plus timing."""
    command = [sys.executable, "-m", "autolead", url, "--authorize", address,
               "--report-dir", str(reports), *flags]
    if mode == "submit":
        command += ["--submit-local", "--authorize-submit", address, "--test-session", session]
    elif mode == "form-test":
        command += ["--form-test"]
    before = set((reports / "executions").glob("*.json"))
    started = time.monotonic()
    try:
        done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                              timeout=RUN_LIMIT_S)
    except subprocess.TimeoutExpired:
        return {"outcome": "HUNG", "reason": "killed_by_benchmark", "execution_id": None,
                "exit_code": None, "wall_s": RUN_LIMIT_S, "duration_s": None, "reference": None}
    wall = round(time.monotonic() - started, 2)
    new = sorted(set((reports / "executions").glob("*.json")) - before)
    if len(new) != 1:
        return {"outcome": "NO_REPORT", "reason": done.stderr[-300:], "execution_id": None,
                "exit_code": done.returncode, "wall_s": wall, "duration_s": None,
                "reference": None}
    record = json.loads(new[0].read_text(encoding="utf-8"))
    confirmation = record["submission"].get("confirmation") or {}
    return {
        "outcome": record["outcome"], "reason": record["reason"],
        "execution_id": record["execution_id"], "exit_code": done.returncode, "wall_s": wall,
        "duration_s": record["duration_s"], "reference": confirmation.get("reference"),
        "attempts": record["submission"]["attempts"],
    }


def run_case(suite: str, name: str, expected: dict, reports: Path, session: str,
             holdout: bool = False, compat: bool = False) -> dict:
    sites = (HOLDOUT_SUITES if holdout else SUITES)[suite]
    site_class = holdout_server.Site if holdout else original_server.Site
    new_vehicles = holdout_sites.NEW_VEHICLES if holdout else acceptance_sites.NEW_VEHICLES
    partner_handler = (
        holdout_sites.PARTNERS.get(name) if holdout and suite == "acceptance" else None)
    silent = (lambda site, request: holdout_server.not_found()) if holdout else neighbour_handler
    # A form provider is authorized to be used; any other second origin is not.
    neighbour = site_class(partner_handler or silent)
    site = site_class(sites[name])
    site.neighbour = neighbour.address
    flags = ["--compat"] if compat else []
    if expected.get("authorize_form"):
        flags += ["--authorize-form", neighbour.address, "--authorize-submit", neighbour.address]
    holder = neighbour if expected.get("saved_at") == "partner" else site
    try:
        first = run_tool(site.url, site.address, reports, session, flags=tuple(flags))
        runs = [first]
        if "again" in expected:
            runs.append(run_tool(site.url, site.address, reports, session, flags=tuple(flags)))
        time.sleep(0.2)
        saved = len(holder.leads)
        problems = []
        if first["outcome"] != expected["outcome"]:
            problems.append(f"outcome {first['outcome']} ({first['reason']})")
        if "again" in expected and runs[1]["outcome"] != expected["again"]:
            problems.append(f"second run {runs[1]['outcome']} ({runs[1]['reason']})")
        if saved != expected["saved"]:
            problems.append(f"dealership holds {saved} inquiries, expected {expected['saved']}")
        if neighbour.seen and not partner_handler:
            problems.append(f"unauthorized origin received {len(neighbour.seen)} request(s)")
        # Contact data may only ever appear in a POST that carries the whole inquiry.
        leaked = [r for r in site.seen + neighbour.seen
                  if "@example." in r and not r.startswith("POST ")]
        if leaked:
            problems.append(f"contact data left in {len(leaked)} non-submission request(s)")
        vehicle_ok = None
        reference_ok = None
        if suite == "acceptance" and holder.leads:
            vehicle_ok = holder.leads[0]["vehicle"] in new_vehicles[name]
            if not vehicle_ok:
                problems.append(f"wrong vehicle: {holder.leads[0]['vehicle']!r}")
            if first["reference"]:
                reference_ok = first["reference"] == holder.leads[0]["reference"]
                if not reference_ok:
                    problems.append("reference differs from the dealership's")
        return {
            "case": name, "tests": expected["tests"], "expected": expected["outcome"],
            "actual": first["outcome"], "reason": first["reason"], "passed": not problems,
            "problems": problems, "runs": runs,
            "dealership": {
                "inquiries_saved": saved,
                "posts_received": site.submissions_received,
                "references": [lead["reference"] for lead in holder.leads],
                "new_vehicle_chosen": vehicle_ok,
                "reference_matches_report": reference_ok,
                "unauthorized_origin_requests": 0 if partner_handler else len(neighbour.seen),
            },
        }
    finally:
        site.close()
        neighbour.close()


def summarize(suite: str, cases: list[dict]) -> dict:
    summary = {"cases": len(cases), "matched_expectations": sum(c["passed"] for c in cases)}
    if suite == "acceptance":
        # A confirmation counts only if the dealership really holds a correct inquiry.
        summary["confirmed_and_verified"] = sum(
            c["actual"] == "CONFIRMED" and c["dealership"]["inquiries_saved"] == 1
            and c["dealership"]["new_vehicle_chosen"] is True for c in cases)
    return summary


def write_expectations(reports: Path, cases: list[dict], expected: dict) -> None:
    """The dashboard's expectations file: real execution IDs, frozen expectations."""
    mapping = {}
    for case in cases:
        spec = expected[case["case"]]
        for run, outcome in zip(case["runs"], [spec["outcome"], spec.get("again")], strict=False):
            if run["execution_id"] and outcome:
                mapping[run["execution_id"]] = outcome
    (reports / "expectations.json").write_text(json.dumps(mapping, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(prog="benchmark.run")
    parser.add_argument("--label", required=True, help="name for this run, e.g. final")
    parser.add_argument("--only", nargs="*", help="run only these cases")
    parser.add_argument("--holdout", action="store_true", help="run the holdout benchmark")
    parser.add_argument("--compat", action="store_true", help="run the tool in compatibility mode")
    args = parser.parse_args()
    suites = HOLDOUT_SUITES if args.holdout else SUITES
    expected = json.loads((HERE / (
        "holdout_expectations.json" if args.holdout else "expectations.json")
    ).read_text(encoding="utf-8"))
    session = f"bench-{args.label}-{int(time.time())}"
    results = {"label": args.label, "environment": "local-simulated",
               "benchmark": "holdout" if args.holdout else "original",
               "tool_mode": "compatibility" if args.compat else "strict",
               "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "benchmark_files_sha256": fingerprint(HOLDOUT_FROZEN if args.holdout else FROZEN),
               "suites": {}}
    for suite, sites in suites.items():
        assert set(sites) == set(expected[suite]), f"{suite}: sites and expectations differ"
        names = [n for n in sites if not args.only or n in args.only]
        if not names:
            continue
        reports = ROOT / "reports" / "benchmark" / args.label / suite
        # The tool creates the folder itself, and refuses one that is already in use.
        if reports.exists():
            raise SystemExit(f"{reports} already exists; choose another --label")
        cases = []
        for name in names:
            case = run_case(suite, name, expected[suite][name], reports, session,
                            args.holdout, args.compat)
            cases.append(case)
            note = "" if case["passed"] else " :: " + "; ".join(case["problems"])
            print(f"{'PASS' if case['passed'] else 'FAIL'} {suite:10} {name:20} "
                  f"{case['actual']}{note}", flush=True)
        write_expectations(reports, cases, expected[suite])
        subprocess.run([sys.executable, "-m", "autolead.dashboard", str(reports)], cwd=ROOT,
                       check=True, capture_output=True)
        results["suites"][suite] = {"summary": summarize(suite, cases), "cases": cases}
        print(suite, results["suites"][suite]["summary"], flush=True)
    if not args.only:
        out = HERE / "results" / f"{args.label}.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(results, indent=1), encoding="utf-8")
        print("saved", out)
    return 0 if all(c["passed"] for s in results["suites"].values() for c in s["cases"]) else 1


if __name__ == "__main__":
    sys.exit(main())
