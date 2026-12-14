"""Written permission to use sites beyond this computer. Designed and tested; OFF.

A scope file lists, per site, exactly what may be done there:

    {"version": 1,
     "contact": {"email": "...", "phone": "..."},        (optional, approved test inbox)
     "sites": [{"host": "dealer.example.com", "browse": true, "fill": true,
                "submit": false, "form_hosts": ["leads.provider.example"],
                "approved_by": "name", "approved_on": "2026-12-12"}]}

Rules, all enforced in code:
  - HTTPS only, port 443, exact host names (no wildcards, no IP addresses);
  - browse, fill and submit are separate, and each needs the one before it;
  - a form provider's host needs a listing of its own to be submitted to;
  - every entry names who approved it and when.

`EXTERNAL_ACCESS_ENABLED` is False and stays False until the owner approves
specific sites and a test plan. While it is False every external request is
refused, whatever a scope file says. If it is ever set to True, requests still go
only through the checking gateway (transport.py), which looks at the switch, the
approved host names and the destination address again.
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from autolead.models import Blocked

EXTERNAL_ACCESS_ENABLED = False

PERMISSIONS = ("browse", "fill", "submit")
HOST = re.compile(r"(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}")
SITE_KEYS = {"host", "browse", "fill", "submit", "form_hosts", "approved_by", "approved_on"}


class ScopeError(ValueError):
    """The scope file is not acceptable. The message says why, without quoting it."""


@dataclass(frozen=True)
class SitePermission:
    host: str
    browse: bool
    fill: bool
    submit: bool
    form_hosts: tuple[str, ...]
    approved_by: str
    approved_on: str


@dataclass(frozen=True)
class Scope:
    sites: tuple[SitePermission, ...]
    contact_email: str | None = None
    contact_phone: str | None = None


def valid_host(host: object) -> bool:
    return isinstance(host, str) and bool(HOST.fullmatch(host)) and not host.endswith(
        (".local", ".localhost", ".internal"))


def parse_scope(data: object) -> Scope:
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ScopeError("scope: version must be 1")
    if set(data) - {"version", "contact", "sites"}:
        raise ScopeError("scope: unknown setting")
    sites = []
    for entry in data.get("sites", []):
        if not isinstance(entry, dict) or set(entry) - SITE_KEYS:
            raise ScopeError("scope: unknown setting in a site entry")
        host = entry.get("host")
        if not valid_host(host):
            raise ScopeError("scope: each host must be an exact domain name")
        flags = {name: entry.get(name, False) for name in PERMISSIONS}
        if any(not isinstance(value, bool) for value in flags.values()):
            raise ScopeError("scope: browse, fill and submit must be true or false")
        if (flags["fill"] and not flags["browse"]) or (flags["submit"] and not flags["fill"]):
            raise ScopeError("scope: fill needs browse, and submit needs fill")
        forms = entry.get("form_hosts", [])
        if not isinstance(forms, list) or not all(valid_host(h) for h in forms):
            raise ScopeError("scope: form_hosts must be exact domain names")
        who, when = entry.get("approved_by"), entry.get("approved_on")
        if not (isinstance(who, str) and who.strip()):
            raise ScopeError("scope: every site needs approved_by")
        try:
            date.fromisoformat(str(when))
        except ValueError:
            raise ScopeError("scope: approved_on must be a date like 2026-12-12") from None
        sites.append(SitePermission(host, flags["browse"], flags["fill"], flags["submit"],
                                    tuple(forms), who.strip(), str(when)))
    if len({s.host for s in sites}) != len(sites):
        raise ScopeError("scope: a host is listed twice")
    contact = data.get("contact") or {}
    if not isinstance(contact, dict) or set(contact) - {"email", "phone"}:
        raise ScopeError("scope: contact may only hold email and phone")
    return Scope(tuple(sites), contact.get("email"), contact.get("phone"))


def load_scope(path: Path) -> Scope:
    try:
        return parse_scope(json.loads(Path(path).read_text(encoding="utf-8-sig")))
    except (OSError, json.JSONDecodeError):
        raise ScopeError("scope: the file could not be read as JSON") from None


def check_external(url: str, scope: Scope, permission: str):
    """The origin of `url`, if the scope allows `permission` there. Otherwise Blocked."""
    from autolead.safety import parse_origin  # imported here: safety imports this module

    origin = parse_origin(url)
    if origin.scheme != "https":
        raise Blocked("https_required")
    if origin.port != 443:
        raise Blocked("port_not_authorized")
    site = next((s for s in scope.sites if s.host == origin.host), None)
    if site is None:
        raise Blocked("host_not_in_scope")
    if not getattr(site, permission):
        raise Blocked(f"{permission}_not_permitted")
    if not EXTERNAL_ACCESS_ENABLED:
        raise Blocked("external_access_disabled")
    return origin
