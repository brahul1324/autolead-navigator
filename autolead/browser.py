"""Browser lifecycle and network control.

Uses Playwright's own Chromium with an empty profile, never the user's browser.
Its sandbox is always on; if it cannot start that way, nothing runs.

The browser itself has no network: its proxy is a local "black hole" that never
forwards anything. Pages load only because the guard fetches them on the
browser's behalf, and only with GET or HEAD from the one authorized origin.
Before any contact data is typed in a form test, the guard is sealed for good.
(Submission mode uses its own guard, in submit.py.)
"""

import contextlib
import re
import secrets
import socketserver
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import urlsplit

from playwright.sync_api import (
    APIRequestContext,
    Browser,
    BrowserContext,
    Page,
    Route,
    sync_playwright,
)
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from autolead.config import Config
from autolead.models import Blocked, Failed
from autolead.safety import (
    LOCAL_HOSTS,
    BadRedirect,
    Origin,
    authorize_form_origins,
    connection_target,
    is_external,
    redact_url,
    redirect_target,
    same_origin,
)
from autolead.sandbox import sandbox_verified
from autolead.trace import Trace
from autolead.transport import Gateway, gateway, require_certificate_checking

MAX_REDIRECTS = 5

CHROMIUM_ARGS = [
    # Chromium cannot resolve any non-local name.
    "--host-resolver-rules=MAP * ~NOTFOUND, "
    + ", ".join(f"EXCLUDE {host}" for host in sorted(LOCAL_HOSTS)),
    # No WebRTC traffic outside the (dead) proxy.
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
]

# Installed before any page script runs, in form-test and submission modes. A
# second line of defence only: the network guard is what stops data leaving.
_NO_SUBMIT_TEMPLATE = """
(() => {
    window.__autoleadPrevented = 0;
    const prevent = event => {
        event.preventDefault();
        event.stopImmediatePropagation();
        window.__autoleadPrevented += 1;
    };
    const noEnter = event => {
        if (event.key === 'Enter' && event.target.tagName !== 'TEXTAREA') prevent(event);
    };
    window.addEventListener('submit', prevent, true);
    window.addEventListener('keydown', noEnter, true);
    const realSubmit = HTMLFormElement.prototype.submit;
    const realRequestSubmit = HTMLFormElement.prototype.requestSubmit;
    HTMLFormElement.prototype.submit = function () { window.__autoleadPrevented += 1; };
    HTMLFormElement.prototype.requestSubmit = function () { window.__autoleadPrevented += 1; };
    __HOOK__
    delete window.RTCPeerConnection;
    delete window.webkitRTCPeerConnection;
})();
"""


def no_submit_script(release_name: str | None = None) -> str:
    """Block form submission. With a release name, the tool can remove the blocker,
    which it does after the page's own scripts have been switched off (strict mode)
    or, in compatibility mode, after the form has been verified."""
    hook = ""
    if release_name:
        hook = (f"Object.defineProperty(window, '{release_name}', {{value: () => {{"
                " window.removeEventListener('submit', prevent, true);"
                " window.removeEventListener('keydown', noEnter, true);"
                " HTMLFormElement.prototype.submit = realSubmit;"
                " HTMLFormElement.prototype.requestSubmit = realRequestSubmit; }});")
    return _NO_SUBMIT_TEMPLATE.replace("__HOOK__", hook)


class BlackHole(socketserver.ThreadingTCPServer):
    """A proxy that accepts connections and drops them. Nothing is forwarded."""

    daemon_threads = True

    def __init__(self):
        self.attempts = 0

        class Drop(socketserver.BaseRequestHandler):
            def handle(handler):
                self.attempts += 1

        super().__init__(("127.0.0.1", 0), Drop)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


@contextmanager
def black_hole() -> Iterator[BlackHole]:
    server = BlackHole()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


class NetworkGuard:
    """Inspects every request.

    Playwright does not show server redirects to request handlers, so redirects
    are never left to the browser: each destination is checked here first.
    """

    def __init__(self, origin: Origin, timeout_ms: float, fetcher: APIRequestContext):
        self.origin = origin
        self.timeout_ms = timeout_ms
        self.fetcher = fetcher  # the only thing here that can reach the network
        self.extra_origins: frozenset[Origin] = frozenset()  # authorized form providers
        self.compat = False  # compatibility mode: see Config.compatibility
        self.blocked: list[str] = []
        self.blocked_after_seal: list[str] = []
        self.main_page: Page | None = None
        self.redirect_to: str | None = None  # next hop for the main page
        self.refused_redirect: str | None = None  # why the main page's redirect was refused
        self.timed_out = False
        self.external = is_external(origin)  # requests go through the checking gateway
        self.gateway: Gateway | None = None
        self.certificate_refused = False
        self.user_agent: str | None = None  # taken before any page script has run
        self._sealed = False

    @property
    def sealed(self) -> bool:
        """True while every request is refused."""
        return self._sealed

    def init_script(self, config: Config) -> str | None:
        return no_submit_script() if config.form_test else None

    def origin_for(self, url: str) -> Origin | None:
        """The authorized origin `url` belongs to, if any."""
        return next((o for o in (self.origin, *self.extra_origins) if same_origin(url, o)), None)

    def allows(self, url: str) -> bool:
        return self.origin_for(url) is not None

    def fetch(self, url: str, headers: dict | None = None, **options):
        """The ONLY way out to the network. Refuses any other destination."""
        target, extra = connection_target(
            url, self.origin, tuple(self.extra_origins), self.external)
        try:
            return self.fetcher.fetch(
                target, headers={**(headers or {}), **extra}, max_redirects=0, **options)
        except PlaywrightError as error:
            if re.search(r"certificate|cert_|altnames", str(error), re.I):
                self.certificate_refused = True
            raise

    def seal(self) -> None:
        """Refuse every request from now on. There is deliberately no unseal."""
        self._sealed = True

    def reset(self) -> None:
        self.redirect_to = None
        self.refused_redirect = None
        self.timed_out = False

    def handle(self, route: Route) -> None:
        request = route.request
        url = request.url
        if self._sealed:
            # Path only: a query string could contain typed contact data.
            self.blocked_after_seal.append(f"{request.method} {urlsplit(url).path}")
            route.abort("blockedbyclient")
            return
        if request.method not in ("GET", "HEAD") or not self.allows(url):
            self._block(route, f"{request.method} {redact_url(url)}")
            return

        is_main_navigation = (
            request.is_navigation_request()
            and self.main_page is not None
            and request.frame == self.main_page.main_frame
        )
        self.user_agent = self.user_agent or request.headers.get("user-agent")
        try:
            for _ in range(MAX_REDIRECTS + 1):
                response = self.fetch(
                    url, method=request.method, headers=request.headers, timeout=self.timeout_ms)
                location = response.headers.get("location")
                if not (300 <= response.status < 400 and location):
                    route.fulfill(response=response)
                    return
                try:
                    url = redirect_target(url, location, self.origin_for(url) or self.origin)
                except BadRedirect as refused:
                    if is_main_navigation:
                        self.refused_redirect = refused.reason
                    self._block(route, f"REDIRECT {refused.shown}")
                    return
                if is_main_navigation:
                    # Answer with a blank page; Session.goto then requests the
                    # new address, which passes through this guard again.
                    self.redirect_to = url
                    route.fulfill(status=200, content_type="text/html", body="")
                    return
            route.abort()
        except PlaywrightTimeoutError:
            self.timed_out = True
            route.abort("timedout")
        except PlaywrightError:
            route.abort("failed")

    def _block(self, route: Route, description: str) -> None:
        self.blocked.append(description)
        route.abort("blockedbyclient")


class Session:
    """One browser page plus the limits that apply to it."""

    def __init__(
        self,
        browser: Browser,
        context: BrowserContext,
        page: Page,
        guard: NetworkGuard,
        proxy: BlackHole,
        config: Config,
    ):
        self.browser = browser
        self.context = context
        self.page = page
        self.guard = guard
        self.proxy = proxy
        self.config = config
        self.isolated = False
        self.visited: list[str] = []
        self.trace = Trace()  # replaced by the runner's own
        self.deadline = time.monotonic() + config.run_timeout_s

    def check_time(self) -> None:
        # ">=" because the Windows clock can return the same value twice.
        if time.monotonic() >= self.deadline:
            raise Failed("run_timeout")

    def goto(self, url: str) -> int:
        """Open a page on the authorized origin and return its HTTP status."""
        for _ in range(MAX_REDIRECTS + 1):
            self.check_time()
            if not same_origin(url, self.guard.origin):
                raise Blocked("unexpected_origin")
            self.guard.reset()
            remaining_ms = (self.deadline - time.monotonic()) * 1000
            timeout_ms = max(1, min(self.config.step_timeout_s * 1000, remaining_ms))
            try:
                response = self.page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
            except PlaywrightTimeoutError:
                self.check_time()  # report the overall limit if that is what ran out
                raise Failed("page_timeout") from None
            except PlaywrightError:
                if self.guard.refused_redirect:
                    raise Blocked(self.guard.refused_redirect) from None
                if self.guard.certificate_refused:
                    raise Blocked("certificate_invalid") from None
                if self.guard.gateway and self.guard.gateway.refusals:
                    raise Blocked(self.guard.gateway.refusals[-1]) from None
                if self.guard.timed_out:
                    raise Failed("page_timeout") from None
                raise Failed("navigation_failed") from None
            if self.guard.redirect_to:
                url = self.guard.redirect_to
                continue
            # Navigating can start new page processes, so check again.
            require_isolation(self.guard.origin, self.browser)
            self.visited.append(url)
            return response.status if response else 0
        raise Failed("too_many_redirects")

    def pause(self, milliseconds: int = 200) -> None:
        # Not time.sleep: Playwright must keep handling requests while we wait.
        self.page.wait_for_timeout(milliseconds)

    def _request_is_refused(self) -> bool:
        """Ask the page to make a request and check that it fails."""
        return self.page.evaluate(
            """async token => {
                try {
                    await fetch(location.origin + '/' + token, {cache: 'no-store'});
                    return false;
                } catch (error) {
                    return true;
                }
            }""",
            f"isolation-probe-{secrets.token_hex(8)}",
        )

    def isolate(self) -> None:
        """Cut the network permanently and verify it. Raise Blocked if unsure."""
        try:
            self.guard.seal()
            seen = len(self.guard.blocked_after_seal)
            refused_by_guard = (
                self._request_is_refused() and len(self.guard.blocked_after_seal) > seen
            )
            self.context.set_offline(True)
            refused_offline = self._request_is_refused()
        except PlaywrightError:
            raise Blocked("isolation_not_established") from None
        if not (refused_by_guard and refused_offline):
            raise Blocked("isolation_not_established")
        self.isolated = True


def require_isolation(origin: Origin, browser: Browser) -> None:
    """Anything beyond this computer needs PROOF of a sandbox, not just a request for one.

    External sites are refused earlier, in safety.py. This is the second lock,
    for the day that changes.
    """
    if origin.host not in LOCAL_HOSTS and not sandbox_verified(browser):
        raise Blocked("browser_sandbox_not_verified")


@contextmanager
def open_browser(
    config: Config, origin: Origin, guard_type: type[NetworkGuard] = NetworkGuard
) -> Iterator[Session]:
    extra = authorize_form_origins(config, origin)
    way_out = contextlib.nullcontext()
    if is_external(origin):
        require_certificate_checking()
        hosts = frozenset(o.host for o in (origin, *extra))
        way_out = gateway(hosts, config.step_timeout_s)
    with black_hole() as proxy, way_out as checked, sync_playwright() as playwright:
        if checked:
            fetcher = playwright.request.new_context(
                proxy={"server": checked.url}, ignore_https_errors=False)
        else:
            fetcher = playwright.request.new_context()
        try:
            browser = playwright.chromium.launch(
                headless=config.headless,
                args=CHROMIUM_ARGS,
                # Playwright turns the sandbox OFF unless asked. There is no fallback.
                chromium_sandbox=True,
                # "<-loopback>" sends local addresses to the proxy too. Chromium skips
                # the proxy for them by default, and Playwright's own override can be
                # switched off by an environment variable, so state it explicitly.
                proxy={"server": proxy.url, "bypass": "<-loopback>"},
            )
        except PlaywrightError as error:
            if "sandbox" in str(error).lower():
                raise Blocked("browser_sandbox_unavailable") from None
            raise
        try:
            context = browser.new_context(service_workers="block", accept_downloads=False)
            guard = guard_type(origin, config.step_timeout_s * 1000, fetcher)
            guard.extra_origins = extra
            guard.gateway = checked
            guard.compat = config.compatibility
            context.route("**/*", guard.handle)
            context.route_web_socket("**/*", lambda socket: socket.close())
            script = guard.init_script(config)
            if script:
                context.add_init_script(script)
            page = context.new_page()
            guard.main_page = page
            require_isolation(origin, browser)
            yield Session(browser, context, page, guard, proxy, config)
        finally:
            browser.close()
            fetcher.dispose()
