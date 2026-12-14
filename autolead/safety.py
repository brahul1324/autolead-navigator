"""URL validation, authorization and detection of blocking pages."""

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from autolead import scope as scope_policy
from autolead.config import Config
from autolead.models import Blocked

# Sites on this computer. Anything else is external and needs a scope file.
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
# Where connections really go. "localhost" is also ::1, where a different program
# may be listening, so no name is ever looked up.
LOOPBACK = "127.0.0.1"

DEFAULT_PORTS = {"http": 80, "https": 443}

BLOCK_STATUSES = {401: "http_401", 403: "http_403", 429: "http_429"}

CAPTCHA_ELEMENTS = (
    '[class*="captcha" i], [id*="captcha" i], [data-sitekey], '
    'iframe[src*="captcha" i], iframe[src*="challenges.cloudflare.com" i]'
)

BLOCK_TEXT = (
    (re.compile(r"verify (that )?you('| a)re (a )?human|are you a robot|i'?m not a robot", re.I),
     "captcha"),
    (re.compile(r"access (to this (page|site) )?(has been )?denied|unusual traffic"
                r"|checking your browser"
                r"|automated (access|requests?) (is |are )?(blocked|detected)",
                re.I),
     "access_denied"),
)


@dataclass(frozen=True)
class Origin:
    scheme: str
    host: str
    port: int

    @property
    def host_port(self) -> str:
        return f"{self.host}:{self.port}"

    @property
    def header(self) -> str:
        """The form browsers use in an Origin header: default ports are left out."""
        port = "" if self.port == DEFAULT_PORTS[self.scheme] else f":{self.port}"
        return f"{self.scheme}://{self.host}{port}"


class BadRedirect(Exception):
    """A redirect that must not be followed. `reason` is a short code."""

    def __init__(self, reason: str, shown: str = "(malformed)"):
        super().__init__(reason)
        self.reason = reason
        self.shown = shown  # safe to log


def parse_origin(url: str) -> Origin:
    """Return the origin of a safe-looking URL, or raise Blocked."""
    if any(ch.isspace() or ord(ch) < 32 for ch in url) or "\\" in url:
        raise Blocked("invalid_url")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise Blocked("invalid_url") from None
    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS:
        raise Blocked("unsupported_scheme")
    if parts.username is not None or parts.password is not None:
        raise Blocked("embedded_credentials")
    if not parts.hostname:
        raise Blocked("invalid_url")
    if port == 0:
        raise Blocked("invalid_port")  # not the same thing as "no port given"
    return Origin(scheme, parts.hostname.lower(), DEFAULT_PORTS[scheme] if port is None else port)


def redirect_target(current: str, location: str, origin: Origin) -> str:
    """Where a Location header leads, if it may be followed. Otherwise raise BadRedirect."""
    # urljoin silently drops tabs and newlines, so look before it does.
    if not location.isprintable():
        raise BadRedirect("invalid_redirect")
    try:
        written = urlsplit(location)
        if written.scheme and not written.netloc:  # "http://" or "http:page"
            raise BadRedirect("invalid_redirect")
        url = urljoin(current, location)
        destination = parse_origin(url)
    except (ValueError, Blocked):
        raise BadRedirect("invalid_redirect") from None
    if destination != origin:
        raise BadRedirect("redirect_to_unexpected_origin", redact_url(url))
    return url


def is_external(origin: Origin) -> bool:
    return origin.host not in LOCAL_HOSTS


def connection_target(
    url: str, origin: Origin, others: tuple[Origin, ...] = (), external: bool = False
) -> tuple[str, dict[str, str]]:
    """The address to really connect to, plus any header needed to go with it.

    The last check before anything is sent: only an authorized origin (the site's
    own, or a listed form provider's). On this computer: always by number. Beyond
    it: only HTTPS, only with `external` (a run whose requests go through the
    checking gateway, see transport.py) and only while external access is on.
    """
    for candidate in (origin, *others):
        if (external and scope_policy.EXTERNAL_ACCESS_ENABLED and is_external(candidate)
                and candidate.scheme == "https" and same_origin(url, candidate)):
            return url, {}
        if candidate.host in LOCAL_HOSTS and same_origin(url, candidate):
            if candidate.host == LOOPBACK:
                return url, {}
            pinned = urlunsplit(urlsplit(url)._replace(netloc=f"{LOOPBACK}:{candidate.port}"))
            return pinned, {"host": candidate.host_port}
    raise Blocked("unexpected_origin")


def authorize_target(url: str, config: Config) -> Origin:
    """Check a start URL BEFORE any browser is opened."""
    origin = parse_origin(url)
    if origin.host not in LOCAL_HOSTS:
        if config.scope is None:
            raise Blocked("external_host_not_allowed")
        return scope_policy.check_external(url, config.scope, "browse")  # refused: see scope.py
    if origin.host_port not in config.authorized_hosts:
        raise Blocked("unauthorized_host")
    return origin


def authorize_submission(origin: Origin, config: Config) -> None:
    """Permission to submit is separate from permission to browse."""
    if origin.host not in LOCAL_HOSTS:
        if config.scope is None:
            raise Blocked("submission_not_authorized")
        scope_policy.check_external(f"{origin.header}/", config.scope, "submit")
        return
    if origin.host_port not in config.authorized_submit_hosts:
        raise Blocked("submission_not_authorized")


def authorize_form_origins(
    config: Config, target: Origin | None = None
) -> frozenset[Origin]:
    """Origins of authorized form providers, only in compatibility mode.

    For a site on this computer they come from --authorize-form and are local. For
    an external site they come from its entry in the scope file, and each provider
    needs a listing of its own that allows browsing it.
    """
    if target is not None and is_external(target):
        if config.authorized_form_hosts:
            raise Blocked("external_form_hosts_come_from_scope")
        sites = {s.host: s for s in config.scope.sites} if config.scope else {}
        listed = sites[target.host].form_hosts if target.host in sites else ()
        return frozenset(
            scope_policy.check_external(f"https://{host}/", config.scope, "browse")
            for host in listed
            if config.compatibility and host in sites and sites[host].browse)
    if not config.authorized_form_hosts:
        return frozenset()
    if not config.compatibility:
        raise Blocked("form_hosts_need_compatibility_mode")
    origins = set()
    for host_port in config.authorized_form_hosts:
        origin = parse_origin(f"http://{host_port}")
        if origin.host not in LOCAL_HOSTS:
            raise Blocked("external_host_not_allowed")
        origins.add(origin)
    return frozenset(origins)


def authorize_fill(url: str, config: Config) -> None:
    """Checked before contact details are typed into the page at `url`. A site on
    this computer needs no separate permission."""
    origin = parse_origin(url)
    if is_external(origin):
        if config.scope is None:
            raise Blocked("fill_not_permitted")
        scope_policy.check_external(url, config.scope, "fill")


def same_origin(url: str, origin: Origin) -> bool:
    try:
        return parse_origin(url) == origin
    except Blocked:
        return False


def redact_url(url: str) -> str:
    """Remove any user:password before a URL is shown or stored."""
    return re.sub(r"(?<=//)[^/?#]*@", "***@", url)


def detect_block(page: Page, status: int | None = None) -> str | None:
    """Return a reason if the page is trying to keep automation out."""
    if status in BLOCK_STATUSES:
        return BLOCK_STATUSES[status]
    for frame in page.frames:
        try:
            if frame.locator(CAPTCHA_ELEMENTS).count():
                return "captcha"
            text = f"{frame.title()}\n{frame.locator('body').inner_text(timeout=1000)}"
        except PlaywrightError:
            continue  # the frame went away or has no body
        for pattern, reason in BLOCK_TEXT:
            if pattern.search(text):
                return reason
    return None
