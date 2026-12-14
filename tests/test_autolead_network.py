"""Network safety regression tests. Every listener is on this computer."""

import socket

import pytest
from fixture_sites import page, run_in_thread, serve
from playwright.sync_api import sync_playwright

from autolead.browser import NetworkGuard, open_browser
from autolead.config import Config
from autolead.safety import parse_origin
from autolead.submit import SubmissionGuard

GUARDS = pytest.mark.parametrize(
    "guard_type", [NetworkGuard, SubmissionGuard], ids=["standard", "submission"])


@GUARDS
@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
@pytest.mark.parametrize("override", [False, True], ids=["default", "env_override"])
def test_local_addresses_always_go_to_the_black_hole(monkeypatch, guard_type, host, override):
    """Regression: an environment variable used to let local traffic skip the proxy."""
    if override:
        monkeypatch.setenv("PLAYWRIGHT_DISABLE_FORCED_CHROMIUM_PROXIED_LOOPBACK", "1")
    with serve({"/direct": page("reached")}) as site:
        url = site.url.replace("127.0.0.1", host)

        def work():
            with open_browser(Config(), parse_origin(url), guard_type) as session:
                session.context.unroute_all()  # remove the guard completely
                with pytest.raises(Exception, match="net::ERR"):
                    session.page.goto(url + "/direct", timeout=5000)

        run_in_thread(work)
        assert site.requests == []


RTC_SCRIPT = """async port => {
    if (!window.RTCPeerConnection) return;
    const peer = new RTCPeerConnection({iceServers: [{urls: 'stun:127.0.0.1:' + port}]});
    peer.createDataChannel('d');
    await peer.setLocalDescription(await peer.createOffer());
    await new Promise(resolve => setTimeout(resolve, 2000));
}"""


def udp_received(use_page) -> bool:
    """Listen for WebRTC's UDP packets while `use_page(port)` runs."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.settimeout(0.5)
        run_in_thread(use_page, listener.getsockname()[1])
        try:
            listener.recvfrom(2048)
            return True
        except OSError:
            return False


def test_webrtc_sends_no_packets():
    with serve({"/": page("x")}) as site:
        def work(port):
            # Discovery mode, where WebRTC is NOT removed by script: this tests
            # the browser setting itself.
            with open_browser(Config(), parse_origin(site.url)) as session:
                session.goto(site.url + "/")
                session.page.evaluate(RTC_SCRIPT, port)

        assert udp_received(work) is False


def test_webrtc_test_can_detect_packets():
    """Control: an unprotected browser does send them, so the test above means something."""
    with serve({"/": page("x")}) as site:
        def work(port):
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                unprotected = browser.new_page()
                unprotected.goto(site.url + "/")
                unprotected.evaluate(RTC_SCRIPT, port)
                browser.close()

        assert udp_received(work) is True


@GUARDS
@pytest.mark.parametrize("script", [
    "new WebSocket('ws://' + location.host + '/leak')",
    "navigator.serviceWorker && navigator.serviceWorker.register('/leak')",
    "new SharedWorker('/worker.js')",
    "navigator.sendBeacon('/leak', 'data')",
    "fetch('/leak', {method: 'POST', body: 'data'})",
], ids=["websocket", "service_worker", "shared_worker", "beacon", "post"])
def test_side_channels_send_nothing(guard_type, script):
    worker = (200, {"Content-Type": "text/javascript"}, "fetch('/leak-from-worker')")
    with serve({"/": page("x"), "/worker.js": worker}) as site:
        def work():
            with open_browser(Config(), parse_origin(site.url), guard_type) as session:
                session.goto(site.url + "/")
                session.page.evaluate(f"() => {{ try {{ {script}; }} catch (e) {{}} }}")
                session.pause(800)

        run_in_thread(work)
        assert not any("leak" in r for r in site.requests)
        assert site.posts == []


def test_locked_submission_guard_refuses_get_requests_too():
    with serve({"/": page("x")}) as site:
        def work():
            origin = parse_origin(site.url)
            with open_browser(Config(), origin, SubmissionGuard) as session:
                session.goto(site.url + "/")
                session.guard.lock()
                session.page.evaluate("() => fetch('/after?v=data').catch(() => {})")
                session.pause(300)
                return session.guard.blocked_after_seal

        assert run_in_thread(work) == ["GET /after"]  # path only, no values
        assert site.requests == ["GET /"]


def test_no_post_is_possible_without_a_permit():
    form = '<form method="post" action="/send"><button>Go</button></form>'
    with serve({"/": page(form)}) as site:
        def work():
            origin = parse_origin(site.url)
            with open_browser(Config(), origin, SubmissionGuard) as session:
                session.goto(site.url + "/")
                session.guard.lock()
                session.page.evaluate(
                    "() => fetch('/send', {method: 'POST'}).catch(() => {})")
                session.page.get_by_role("button").click()  # script blocks it as well
                session.pause(500)
                return session.guard.transmissions

        assert run_in_thread(work) == 0
        assert site.posts == []
