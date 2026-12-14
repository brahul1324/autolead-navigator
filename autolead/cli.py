"""Command line: python -m autolead URL --authorize HOST:PORT"""

import argparse
import json
import logging
import sys
from pathlib import Path

from autolead.config import load_config
from autolead.dashboard import rebuild
from autolead.models import Blocked, Outcome
from autolead.report import ReportError, ReportFolder, write_execution
from autolead.runner import run
from autolead.safety import is_external, parse_origin
from autolead.scope import ScopeError, load_scope
from autolead.trace import Trace

EXIT_CODES = {
    Outcome.VEHICLE_FOUND: 0,
    Outcome.FORM_READY: 0,
    Outcome.CONFIRMED: 0,
    Outcome.NOT_FOUND: 1,
    # 2 is used by argparse for command-line mistakes.
    Outcome.BLOCKED: 3,
    Outcome.ERROR: 4,
    Outcome.CONSENT_REQUIRED: 5,
    Outcome.VALIDATION_FAILED: 6,
    Outcome.SUBMISSION_UNCONFIRMED: 7,  # may have been sent: do not rerun blindly
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="autolead",
        description="Find a new vehicle from a dealership homepage. "
        "Nothing is submitted unless --submit-local or --submit-external is given. "
        "External sites are switched off in this version.",
    )
    parser.add_argument("url", help="dealership homepage URL")
    parser.add_argument(
        "--authorize", action="append", default=[], metavar="HOST:PORT",
        help="permit access to this host and port (or set AUTHORIZED_HOSTS)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--form-test", action="store_true",
        help="also find the inquiry form, cut the network and fill it with synthetic data",
    )
    mode.add_argument(
        "--submit-local", action="store_true",
        help="send ONE synthetic inquiry to a local test site (needs --authorize-submit)",
    )
    mode.add_argument(
        "--submit-external", action="store_true",
        help="send ONE test inquiry to a site approved in --scope (switched off in this version)",
    )
    parser.add_argument(
        "--authorize-submit", action="append", default=[], metavar="HOST:PORT",
        help="permit submitting to this host and port (or set AUTHORIZED_SUBMIT_HOSTS)",
    )
    parser.add_argument(
        "--compat", action="store_true",
        help="compatibility mode: let page scripts run, so forms sent by JavaScript work "
        "(or set COMPATIBILITY_MODE=1). See ARCHITECTURE.md for what changes",
    )
    parser.add_argument(
        "--authorize-form", action="append", default=[], metavar="HOST:PORT",
        help="with --compat: also read, fill and (if also --authorize-submit) submit forms "
        "from this form provider (or set AUTHORIZED_FORM_HOSTS)",
    )
    parser.add_argument(
        "--scope", metavar="FILE",
        help="written permission for sites beyond this computer: browse, fill and submit "
        "per site. External access is switched off in this version",
    )
    parser.add_argument(
        "--report-dir", metavar="FOLDER",
        help="save a JSON report, log, CSV summary and dashboard in this folder",
    )
    parser.add_argument(
        "--screenshots", action="store_true",
        help="with --report-dir: save a picture of the vehicle page (before any typing)",
    )
    parser.add_argument(
        "--test-session", default="default", metavar="NAME",
        help="with --submit-local: use a new name to repeat a test that was already sent",
    )
    parser.add_argument("--headed", action="store_true", help="show the browser window")
    parser.add_argument("--verbose", action="store_true", help="show progress")
    args = parser.parse_args(argv)
    if args.screenshots and not args.report_dir:
        parser.error("--screenshots needs --report-dir")
    # External runs are reported in a subfolder of their own: the dashboard and CSV
    # summary describe local runs only.
    external = is_external_url(args.url)
    report_dir = args.report_dir
    if report_dir and external:
        report_dir = str(Path(report_dir) / "external")
    folder = ReportFolder(report_dir) if report_dir else None
    if folder:
        try:
            folder.prepare()  # find out now, not after a submission
        except ReportError as error:
            parser.error(str(error))

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(message)s",
        stream=sys.stderr,
    )
    settings = {}
    if args.compat:
        settings["compatibility"] = True
    if args.scope:
        try:
            settings["scope"] = load_scope(args.scope)
        except ScopeError as error:
            parser.error(str(error))
    config = load_config(
        extra_hosts=args.authorize,
        extra_submit_hosts=args.authorize_submit,
        extra_form_hosts=args.authorize_form,
        headless=not args.headed,
        form_test=args.form_test,
        submit_local=args.submit_local,
        submit_external=args.submit_external,
        test_session=args.test_session,
        **settings,
    )
    trace = Trace(want_screenshot=args.screenshots)
    result = run(args.url, config, trace)
    print(json.dumps(result.to_dict(), indent=2))
    exit_code = EXIT_CODES.get(result.outcome, 4)
    if folder:
        save_report(folder, result, trace, config, exit_code, summarise=not external)
    return exit_code


def is_external_url(url: str) -> bool:
    try:
        return is_external(parse_origin(url))
    except Blocked:
        return False


def save_report(folder, result, trace, config, exit_code, summarise=True) -> None:
    """A reporting problem is announced but never changes the run's own result."""
    try:
        path = write_execution(folder, result, trace, config, exit_code)
        print(f"Report: {path}", file=sys.stderr)
        if summarise:
            print(f"Dashboard: {rebuild(folder)}", file=sys.stderr)
    except Exception as error:
        print(f"WARNING: the report could not be saved ({type(error).__name__}). "
              "The result above is still correct.", file=sys.stderr)
