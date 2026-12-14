"""Recognise a hidden field that names the vehicle being asked about.

Many inquiry forms carry a hidden VIN, stock number or inventory ID. Such a field
is accepted without any per-site setup only if BOTH are true:

  1. its NAME says it identifies a vehicle (vin, stock_number, vehicle_id, unit...);
  2. its VALUE matches the vehicle the tool selected, according to something that
     is not the form: the inventory link the tool followed, or a VIN or stock
     number printed with its label on the vehicle page.

A matching name alone, or a matching value alone, permits nothing.

A value with no digit (such as "ridge-runner") needs more, because ordinary words
turn up in addresses: it must be in the inventory link, every word of it must be
in the selected vehicle's name, and no other listed vehicle's name may have them
all. So "car" or "details" identifies nothing.
"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote, urlsplit

NOUNS = "vin|vehicle|veh|vid|stock|inventory|unit|car|model|listing"
FILLERS = "id|no|num|number|ref|code"  # may accompany a noun, never stand alone
VEHICLE_NAME = re.compile(rf"(?:{FILLERS})*(?:{NOUNS})(?:{NOUNS}|{FILLERS})*")

IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
VIN = re.compile(r"[A-HJ-NPR-Z0-9]{17}", re.I)  # VINs never use I, O or Q
VIN_ON_PAGE = re.compile(r"\bVIN\b\s*[:#]?\s*\b([A-HJ-NPR-Z0-9]{17})\b", re.I)
STOCK_ON_PAGE = re.compile(
    r"\bstock\s*(?:#|no\b\.?|number\b|id\b)\s*[:#]?\s*((?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{1,29})\b",
    re.I,
)


@dataclass(frozen=True)
class VehicleFacts:
    """What is known about the selected vehicle, independently of any form."""

    url_ids: frozenset[str] = frozenset()  # from the inventory link that was followed
    vins: frozenset[str] = frozenset()  # printed on the vehicle page, upper case
    stocks: frozenset[str] = frozenset()  # printed on the vehicle page, upper case
    other_url_ids: frozenset[str] = frozenset()  # identifiers in the other vehicles' links
    title: str = ""  # the selected vehicle's name in the inventory
    other_titles: tuple[str, ...] = ()  # the names of the other vehicles listed


NOTHING_KNOWN = VehicleFacts()


def plain_name(name: str) -> str:
    """"Stock_Number", "stockNumber", "stock[number]" -> "stocknumber"."""
    return re.sub(r"[^a-z]", "", name.lower())


def url_identifiers(url: str) -> frozenset[str]:
    """The vehicle's own identifier in its address: the LAST part of the path, and
    any query value whose name is "id" or names a vehicle. Nothing else."""
    parts = urlsplit(url)
    segments = [unquote(s) for s in parts.path.split("/") if s]
    found = set(segments[-1:])
    found.update(
        value for name, value in parse_qsl(parts.query)
        if plain_name(name) == "id" or VEHICLE_NAME.fullmatch(plain_name(name)))
    return frozenset(v for v in found if IDENTIFIER.fullmatch(v))


def words(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"[a-z]+", text.lower()))


def names_only_this_vehicle(value: str, facts: VehicleFacts) -> bool:
    wanted = words(value)
    return (
        bool(wanted and facts.other_titles)  # with one vehicle, nothing to tell apart
        and wanted <= words(facts.title)
        and not any(wanted <= words(other) for other in facts.other_titles)
    )


# A field with this in its name is about something else: never taken for a vehicle ID.
NOT_A_VEHICLE_FIELD = re.compile(
    r"opt|consent|subscri|market|news|mail|phone|tel|sms|call|text|agree|accept|contact|name"
    r"|zip|postal|address|birth|ssn|pass|auth|session|token|csrf|promo|coupon|campaign"
    r"|source|medium|utm|referr|lead|trade|financ|credit|price|offer")


def vehicle_facts(
    listing_url: str, page_text: str, title: str = "", other_titles: tuple[str, ...] = (),
    other_urls: tuple[str, ...] = (),
) -> VehicleFacts:
    def only(pattern: re.Pattern) -> frozenset[str]:
        # Two different values (say, a "similar vehicles" list) cannot be told
        # apart, so neither counts.
        found = frozenset(v.upper() for v in pattern.findall(page_text))
        return found if len(found) == 1 else frozenset()

    return VehicleFacts(
        url_ids=url_identifiers(listing_url),
        vins=only(VIN_ON_PAGE),
        stocks=only(STOCK_ON_PAGE),
        title=title,
        other_titles=other_titles,
        other_url_ids=frozenset().union(*(url_identifiers(u) for u in other_urls)),
    )


def unnamed_vehicle_id(name: str, value: str, facts: VehicleFacts) -> bool:
    """Compatibility mode: a field whose NAME says nothing (such as "v" or "x"), but
    whose value is exactly the selected vehicle's own identifier from its link, that
    no other listed vehicle has. It tells the dealer nothing the address did not."""
    field = plain_name(name)
    if NOT_A_VEHICLE_FIELD.search(field) or not IDENTIFIER.fullmatch(value):
        return False
    if value not in facts.url_ids or value in facts.other_url_ids:
        return False
    return any(character.isdigit() for character in value) or names_only_this_vehicle(value, facts)


def corroborated(name: str, value: str, facts: VehicleFacts, loose: bool = False) -> bool:
    """True if this hidden field certainly names the selected vehicle. `loose`
    (compatibility mode) also accepts a vehicle's own identifier under any harmless name."""
    field = plain_name(name)
    if not VEHICLE_NAME.fullmatch(field):
        return loose and unnamed_vehicle_id(name, value, facts)
    if not IDENTIFIER.fullmatch(value):
        return False
    if not any(character.isdigit() for character in value):
        return value in facts.url_ids and names_only_this_vehicle(value, facts)
    upper = value.upper()
    in_address = value in facts.url_ids
    if re.fullmatch(r"(vehicle|veh|car)?vin(number|no|num|code|id)?", field):
        return bool(VIN.fullmatch(value)) and (upper in facts.vins or in_address)
    if "stock" in field:
        return upper in facts.stocks or in_address
    return in_address or upper in facts.vins or upper in facts.stocks
