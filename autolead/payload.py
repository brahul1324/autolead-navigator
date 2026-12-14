"""Decide exactly what a submission is allowed to contain.

The page does not get a say. A field can carry a value for one of four reasons:

  1. the tool typed or selected that value itself;
  2. it is a HIDDEN field that certainly names the selected vehicle (identifiers.py);
  3. it is a HIDDEN field that the operator named in PERMITTED_HIDDEN_FIELDS;
  4. it is the submit button, named with its value in PERMITTED_SUBMIT_BUTTONS.
  5. (compatibility mode only) it is an anti-forgery or session token: the name says
     so, the value is opaque, and it was in the page before anything was typed.

Every other field must be empty. Nothing is trusted because of how it looks: not
a value shaped like a security token, and not one that repeats the page address.

Everything is compared with a snapshot taken BEFORE anything was typed, so the
page cannot add fields, change values or copy what was typed somewhere else.
"""

import re
from collections import Counter

from autolead.filling import FillPlan
from autolead.identifiers import NOTHING_KNOWN, VehicleFacts, corroborated
from autolead.models import Blocked, Contact
from autolead.trusted import run_isolated

# A hidden field permitted by name alone may hold an identifier or token: no
# spaces, no "@", nothing that reads as text. Anything else needs "name=value".
HIDDEN_VALUE = re.compile(r"[A-Za-z0-9+/=_.:|-]{0,512}")

# Compatibility mode: names of anti-forgery and session tokens, and what their values
# look like (long, letters and digits, nothing a person would write).
TOKEN_NAME = re.compile(
    r"csrf|xsrf|antiforgery|authenticity|requestverification|nonce|formtoken|^_?token$|[_-]token$")
TOKEN_VALUE = re.compile(r"(?=.*\d)(?=.*[A-Za-z])[A-Za-z0-9+/=_.:-]{8,512}")

SNAPSHOT_SCRIPT = r"""
control => {
    const form = control.closest('form');
    if (!form) return null;
    const attr = (el, name) => el.getAttribute(name) || '';
    const url = new URL(attr(form, 'action') || location.href, document.baseURI);
    url.hash = '';
    // A disabled option is never sent, even when it is the one showing.
    const enabled = options => Array.from(options)
        .filter(o => !o.matches(':disabled')).map(o => o.value);
    return {
        action: url.href,
        buttons: Array.from(form.querySelectorAll(
                'button:not([type]), button[type="submit"], input[type="submit"], '
                + 'input[type="image"]'))
            .map(b => [attr(b, 'name'), attr(b, 'value')]),
        // form.elements also includes controls elsewhere that point at this form.
        controls: Array.from(form.elements)
            .filter(e => ['INPUT', 'SELECT', 'TEXTAREA'].includes(e.tagName)
                && !['submit', 'button', 'image', 'reset'].includes(e.type))
            .map(e => ({
                ref: attr(e, 'data-autolead-ref'), name: attr(e, 'name'), type: e.type,
                value: e.value, disabled: e.matches(':disabled'),
                options: e.tagName === 'SELECT' ? enabled(e.options) : null,
                selected: e.tagName === 'SELECT' ? enabled(e.selectedOptions) : null,
            })),
    };
}
"""


def snapshot_form(context, page, ref: str, frame=None) -> dict:
    """Record the form holding field `ref`, as it is before anything is typed."""
    found = run_isolated(context, page, ref, SNAPSHOT_SCRIPT, frame=frame)
    if found is None:
        raise Blocked("unsupported_form")
    return found


def contains_contact(text: str, contact: Contact) -> bool:
    secrets = (contact.email, contact.phone, contact.message, contact.full_name)
    return any(value and value.lower() in text.lower() for value in secrets)


def hidden_permitted(name: str, value: str, contact: Contact, permitted: frozenset[str]) -> bool:
    """True only if the operator listed this hidden field. Entries are "name" or
    "name=exact value", with the name in lower case. Never contact details."""
    if contains_contact(value, contact):
        return False
    if f"{name.lower()}={value}" in permitted:
        return True
    return name.lower() in permitted and bool(HIDDEN_VALUE.fullmatch(value))


def is_session_token(name: str, value: str, contact: Contact) -> bool:
    return bool(
        TOKEN_NAME.search(name.lower()) and TOKEN_VALUE.fullmatch(value)
        and not contains_contact(value, contact))


def authorized_submitter(
    button: dict, baseline: dict, contact: Contact, permitted: frozenset[str]
) -> tuple[str, str] | None:
    """The submit button's own name and value, if it has a name. Raise unless listed."""
    name, value = button["name"], button["value"]
    if not name:
        return None
    if [name, value] not in baseline["buttons"]:
        raise Blocked("button_changed_by_page")
    if contains_contact(value, contact) or f"{name.lower()}={value}" not in permitted:
        raise Blocked("submit_button_not_permitted")
    return name, value


def authorized_fields(
    baseline: dict,
    plan: FillPlan,
    data: list,
    contact: Contact,
    permitted: frozenset[str],
    refused=lambda reason, name: None,
    facts: VehicleFacts = NOTHING_KNOWN,
    compat: bool = False,
) -> tuple[tuple[str, str], ...]:
    """The fields that may be sent, or raise Blocked.

    `data` is what the form would send now. It is only ever CHECKED against the
    permitted fields, never used as the source of them. `permitted` and `facts`
    apply to hidden fields only.
    """

    def refuse(reason: str, name: str):
        refused(reason, name)
        raise Blocked(reason)

    typed = {s.ref: s.value for s in plan.steps if s.action in ("fill", "select")}
    allowed: dict[str, str] = {}
    hidden: set[str] = set()
    for control in baseline["controls"]:
        name, kind = control["name"], control["type"]
        # Unnamed and disabled controls are never sent. Boxes and radio buttons
        # are only sent when ticked, which the tool never permits.
        if not name or control["disabled"] or kind in ("checkbox", "radio", "file"):
            continue
        is_dropdown = kind.startswith("select")
        chosen = control["ref"] in typed
        if is_dropdown and not chosen and not control["selected"]:
            continue  # showing a disabled placeholder: the browser sends nothing
        if name in allowed:
            refuse("duplicate_form_field", name)
        if kind == "hidden":
            value = control["value"]
            known = corroborated(name, value, facts, loose=compat) and not contains_contact(
                value, contact)
            known = known or (compat and is_session_token(name, value, contact))
            if not known and not hidden_permitted(name, value, contact, permitted):
                refuse("hidden_field_not_permitted", name)
            hidden.add(name)
        elif chosen:
            value = typed[control["ref"]]
            if is_dropdown and value not in control["options"]:
                refuse("unexpected_selected_option", name)
        elif is_dropdown:
            # Left as it was: only an empty placeholder says nothing for the person.
            if any(control["selected"]):
                refuse("unexpected_selected_option", name)
            value = ""
        else:
            if control["value"]:
                refuse("unexpected_field_value", name)
            value = ""
        allowed[name] = value

    names = Counter(name for name, _ in data)
    for name, count in names.items():
        if count > 1:
            refuse("duplicate_form_field", name)
        if name not in allowed:
            refuse("unexpected_form_field", name)
    for name in allowed:
        if name not in names:
            refuse("form_changed_by_page", name)
    for name, value in data:
        if value.replace("\r\n", "\n") != allowed[name].replace("\r\n", "\n"):
            refuse("hidden_value_changed" if name in hidden else "unexpected_field_value", name)
    return tuple((name, allowed[name]) for name, _ in data)
