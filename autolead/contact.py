"""Optional contact details for local testing. Only obviously fictional ones pass.

Set any of TEST_FIRST_NAME, TEST_LAST_NAME, TEST_EMAIL, TEST_PHONE and
TEST_MESSAGE. Anything not set keeps its fictional default.
"""

import re
from collections.abc import Mapping
from dataclasses import replace

from autolead.models import SYNTHETIC_CONTACT, Contact

SETTINGS = {
    "first_name": "TEST_FIRST_NAME",
    "last_name": "TEST_LAST_NAME",
    "email": "TEST_EMAIL",
    "phone": "TEST_PHONE",
    "message": "TEST_MESSAGE",
}

# Domains reserved for testing (RFC 2606): mail sent to them reaches nobody.
RESERVED_DOMAINS = ("example.com", "example.net", "example.org")
RESERVED_SUFFIXES = (".example", ".test", ".invalid")

NAME = re.compile(r"[A-Za-z][A-Za-z '\-]{0,39}")
EMAIL = re.compile(r"[A-Za-z0-9._+\-]{1,64}@((?:[A-Za-z0-9\-]+\.)+[A-Za-z]{2,})")
PHONE_CHARACTERS = re.compile(r"\+?[0-9 ().\-]+")
# 555-0100 to 555-0199 are reserved for fiction, with or without an area code.
FICTIONAL_PHONE = re.compile(r"(1?[2-9]\d{2})?55501\d{2}")


def contact_from_settings(settings: Mapping[str, str]) -> Contact:
    """Apply any settings over the defaults. Does not validate."""
    changes = {
        name: settings[key].strip()
        for name, key in SETTINGS.items() if settings.get(key, "").strip()
    }
    return replace(SYNTHETIC_CONTACT, **changes)


def contact_problems(
    contact: Contact, approved_email: str | None = None, approved_phone: str | None = None
) -> list[str]:
    """Names of the settings that are not safe test values. Empty means all fine.

    An email address or phone number that the owner approved in writing (the scope
    file) passes if it matches exactly. Everything else must still be fictional,
    and the name and message must still say it is a test.
    """
    problems = []
    for name in ("first_name", "last_name"):
        if not NAME.fullmatch(getattr(contact, name)):
            problems.append(SETTINGS[name])
    if not re.search(r"\btest\b", contact.full_name, re.I):
        problems.append("name_must_include_Test")

    match = EMAIL.fullmatch(contact.email)
    domain = match.group(1).lower() if match else ""
    approved = bool(match and approved_email) and contact.email.lower() == approved_email.lower()
    if not (approved or domain in RESERVED_DOMAINS or domain.endswith(RESERVED_SUFFIXES)):
        problems.append(SETTINGS["email"])

    digits = re.sub(r"\D", "", contact.phone)
    approved_phone_ok = bool(approved_phone) and digits == re.sub(r"\D", "", approved_phone)
    if not (approved_phone_ok or (
            PHONE_CHARACTERS.fullmatch(contact.phone) and FICTIONAL_PHONE.fullmatch(digits))):
        problems.append(SETTINGS["phone"])

    message = contact.message
    if not (
        re.match(r"TEST\b", message)  # clearly marked as a test
        and 10 <= len(message) <= 500
        and message.isprintable()
        and not re.search(r"https?:|www\.|@", message, re.I)
    ):
        problems.append(SETTINGS["message"])
    return problems
