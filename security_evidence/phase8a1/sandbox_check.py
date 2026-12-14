"""Read the Windows integrity level of every Chromium process, headless and headed.

    python security_evidence/phase8a1/sandbox_check.py

Uses the tool's own launcher. Checks again after each navigation, after frames
are added and after a new page is opened. Local fictional pages only. Headed mode
shows a browser window for a few seconds.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import fixture_forms as forms  # noqa: E402
from observer import observe  # noqa: E402

from autolead import sandbox  # noqa: E402
from autolead.browser import open_browser  # noqa: E402
from autolead.config import Config  # noqa: E402
from autolead.safety import parse_origin  # noqa: E402


def processes(browser) -> list[tuple[str, int, int | None]]:
    session = browser.new_browser_cdp_session()
    try:
        found = session.send("SystemInfo.getProcessInfo")["processInfo"]
    finally:
        session.detach()
    return [(p["type"], p["id"], sandbox.integrity_level(p["id"])) for p in found]


def show(label: str, session) -> bool:
    found = processes(session.browser)
    verified = sandbox.sandbox_verified(session.browser)
    print(f"  {label}")
    for kind, pid, level in found:
        shown = "unreadable" if level is None else f"0x{level:04x}"
        print(f"      {kind:24} pid {pid:<7} integrity {shown}")
    print(f"      sandbox_verified: {verified}")
    return verified


def main() -> int:
    site_pages = forms.dealership(forms.simple_form() + "<iframe src='/new'></iframe>")
    results = []
    for headless in (True, False):
        print(f"\n== {'HEADLESS' if headless else 'HEADED'} ==")
        with observe(site_pages) as site:
            config = Config(headless=headless,
                            authorized_hosts=frozenset({parse_origin(site.url).host_port}))
            with open_browser(config, parse_origin(site.url)) as session:
                results.append(show("after launch (empty page)", session))
                seen = set()
                for path in ("/", "/new", "/car"):
                    session.goto(site.url + path)
                    session.pause(500)
                    results.append(show(f"after navigating to {path}", session))
                    seen |= {p[1] for p in processes(session.browser) if p[0] == "renderer"}
                extra = session.context.new_page()
                extra.set_content("<p>second page</p>")
                results.append(show("after opening a second page", session))
                seen |= {p[1] for p in processes(session.browser) if p[0] == "renderer"}
                print(f"  distinct renderer processes seen: {len(seen)}")
    print(f"\nevery check verified: {all(results)} ({len(results)} checks)")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
