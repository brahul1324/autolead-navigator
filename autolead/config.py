"""Settings. Nothing may be accessed unless its host:port is explicitly authorized."""

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from autolead.contact import contact_from_settings
from autolead.models import SYNTHETIC_CONTACT, Contact
from autolead.scope import Scope


@dataclass(frozen=True)
class Config:
    authorized_hosts: frozenset[str] = frozenset()  # "host:port"
    headless: bool = True
    form_test: bool = False  # also detect the inquiry form and fill it offline
    submit_local: bool = False  # fill and send ONE inquiry to a local test site
    # Send ONE inquiry to an approved external site. Refused while external access
    # is off (scope.py).
    submit_external: bool = False
    authorized_submit_hosts: frozenset[str] = frozenset()  # separate from access
    submit_timeout_s: float = 15.0  # waiting for the server to answer a submission
    confirm_wait_s: float = 5.0  # waiting for a confirmation to appear
    step_timeout_s: float = 15.0  # one page load
    content_wait_s: float = 5.0  # waiting for JavaScript content to appear
    run_timeout_s: float = 120.0  # one whole site
    contact: Contact = SYNTHETIC_CONTACT  # checked in runner.py before use
    test_session: str = "default"  # a new name permits repeating a simulator test
    ledger_path: Path | None = None  # None means the project's own ledger
    # What else a submission may contain, each entry "name" or "name=value" with
    # the name in lower case. Nothing is permitted unless listed. See payload.py.
    permitted_hidden_fields: frozenset[str] = frozenset()  # hidden fields only
    permitted_submit_buttons: frozenset[str] = frozenset()  # "name=value" only
    # Compatibility mode: page scripts keep running, so forms sent by JavaScript and
    # pages with click handlers work. Safety then rests on the network guard, which
    # still lets only the verified content out, once. See ARCHITECTURE.md.
    compatibility: bool = False
    # Other origins (a lead provider) whose forms may be read, filled and, if also
    # listed as a submit host, submitted. Needs compatibility mode.
    authorized_form_hosts: frozenset[str] = frozenset()
    scope: Scope | None = None  # written permission for sites beyond this computer

    @property
    def submitting(self) -> bool:
        return self.submit_local or self.submit_external


def read_env_file(path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE lines. Missing file means no settings."""
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip("\"'")
    return values


def parse_hosts(text: str) -> set[str]:
    return {item.strip().lower() for item in text.split(",") if item.strip()}


def parse_permitted(text: str) -> frozenset[str]:
    """"A, B=Value" -> {"a", "b=Value"}: names ignore case, values do not."""
    entries = set()
    for item in text.split(","):
        name, equals, value = item.strip().partition("=")
        if name.strip():
            entries.add(name.strip().lower() + equals + value.strip())
    return frozenset(entries)


def load_config(
    env_path: Path = Path(".env"),
    extra_hosts: Iterable[str] = (),
    environ: Mapping[str, str] | None = None,
    extra_submit_hosts: Iterable[str] = (),
    extra_form_hosts: Iterable[str] = (),
    **overrides,
) -> Config:
    settings = read_env_file(env_path) | dict(os.environ if environ is None else environ)
    hosts = parse_hosts(settings.get("AUTHORIZED_HOSTS", ""))
    hosts |= parse_hosts(",".join(extra_hosts))
    submit_hosts = parse_hosts(settings.get("AUTHORIZED_SUBMIT_HOSTS", ""))
    submit_hosts |= parse_hosts(",".join(extra_submit_hosts))
    form_hosts = parse_hosts(settings.get("AUTHORIZED_FORM_HOSTS", ""))
    form_hosts |= parse_hosts(",".join(extra_form_hosts))
    compat = settings.get("COMPATIBILITY_MODE", "").strip().lower() in ("1", "true", "yes")
    overrides.setdefault("compatibility", compat)
    return Config(
        authorized_hosts=frozenset(hosts),
        authorized_submit_hosts=frozenset(submit_hosts),
        authorized_form_hosts=frozenset(form_hosts),
        contact=contact_from_settings(settings),
        permitted_hidden_fields=parse_permitted(settings.get("PERMITTED_HIDDEN_FIELDS", "")),
        permitted_submit_buttons=parse_permitted(settings.get("PERMITTED_SUBMIT_BUTTONS", "")),
        **overrides,
    )
