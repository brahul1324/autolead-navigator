"""Recognise vehicle listings and verify a vehicle details page."""

import re
from urllib.parse import urldefrag

from autolead.browser import Session
from autolead.forms import scan
from autolead.models import Vehicle
from autolead.safety import same_origin

YEAR_PATTERN = re.compile(r"\b(?:19[89]\d|20[0-4]\d)\b")
PRICE_PATTERN = re.compile(r"[$€£]\s?\d|\bMSRP\b|call for price", re.I)
NEW_PATTERN = re.compile(r"\bnew\b|\bMSRP\b", re.I)
USED_PATTERN = re.compile(
    r"\bused\b(?! to\b)|\bpre[\s-]?owned\b|\bpreviously owned\b|\bcertified\b|\bcpo\b"
    r"|\bodometer\b|\b\d{1,3},\d{3}\s?(?:miles|mi|km)\b",
    re.I,
)
DETAIL_PATTERN = re.compile(
    r"\bprice\b|\bMSRP\b|\bVIN\b|\bcondition\b|\bspecifications?\b|\bfeatures\b"
    r"|\bavailability\b|\brequest (a )?(quote|info)|[$€£]\s?\d"
    r"|\bmileage\b|\b\d+ miles\b|\bengine\b|\btransmission\b|\bdrivetrain\b|\bstock ?#"
    r"|\b(inquire|enquire|inquiry|enquiry)\b",
    re.I,
)
# "2027 Make Model": how a vehicle is named, as opposed to a sentence mentioning a year.
NAMED_BY_YEAR_PATTERN = re.compile(r"^(?:new\s+)?20[2-4]\d\s+[a-z]", re.I)
INVENTORY_PATTERN = re.compile(r"\b(vehicles?|cars?|inventory|models?|stock|trucks?|suvs?)\b", re.I)

# For each link, find the surrounding block (card, row, list item) that describes
# one vehicle: climb while the parent still mentions at most one model year. A
# table row that links to only one place is one vehicle, however often it says so.
LISTINGS_SCRIPT = r"""
() => {
    const stop = new Set(['BODY', 'MAIN', 'UL', 'OL', 'TABLE', 'TBODY', 'HTML']);
    const years = el => ((el.innerText || '').match(/\b(19[89]\d|20[0-4]\d)\b/g) || []).length;
    const oneRow = el => el.tagName === 'TR'
        && new Set(Array.from(el.querySelectorAll('a[href]'), a => a.href)).size === 1;
    const headings = Array.from(document.querySelectorAll('h1, h2, h3, h4'));
    // The nearest heading above a link says which section of the page it is in.
    const sectionOf = a => {
        let found = '';
        for (const h of headings) {
            if (h.compareDocumentPosition(a) & Node.DOCUMENT_POSITION_FOLLOWING) {
                found = (h.innerText || '').trim();
            } else if (h !== a) break;
        }
        return found;
    };
    return Array.from(document.querySelectorAll('a[href]'))
        .filter(a => !a.closest('nav, header, footer'))
        .map(a => {
            let block = a;
            for (let i = 0; i < 6; i++) {
                const parent = block.parentElement;
                if (!parent || stop.has(parent.tagName)
                        || (years(parent) > 1 && !oneRow(parent))) break;
                block = parent;
            }
            const heading = block.querySelector('h1, h2, h3, h4, h5, h6');
            return {
                href: a.href,
                link: (a.innerText || '').trim(),
                heading: heading ? heading.innerText.trim() : '',
                block: (block.innerText || '').trim(),
                alt: Array.from(block.querySelectorAll('img[alt]'), i => i.alt).join(' '),
                section: sectionOf(a),
            };
        });
}
"""


def vehicle_title(listing: dict) -> str | None:
    """Pick the text naming the vehicle: the first line containing a model year."""
    for source in (listing["heading"], listing["link"], listing["block"], listing["alt"]):
        for line in re.split(r"[\n\t]+", source):
            if YEAR_PATTERN.search(line):
                return " ".join(line.split())[:120]
    return None


def classify_listing(listing: dict, page_says_new: bool, page_is_inventory: bool = False) -> str:
    """Return "new", "used" or "other" (not a vehicle listing)."""
    text = f"{listing['block']} {listing['alt']}"
    title = vehicle_title(listing)
    if not title:
        return "other"
    section = listing.get("section", "")
    if USED_PATTERN.search(f"{text} {listing['link']} {section}"):
        return "used"  # on the listing itself, or under a heading such as "Used Vehicles"
    page_says_new = page_says_new or bool(NEW_PATTERN.search(section))
    says_new = bool(NEW_PATTERN.search(text))
    if says_new or PRICE_PATTERN.search(text):
        return "new" if says_new or page_says_new else "other"
    # No price and no "new": a year alone could be a news article. Accept only a
    # vehicle-style name on a page whose headings say it lists new vehicles.
    listed = page_says_new and page_is_inventory and NAMED_BY_YEAR_PATTERN.match(title)
    return "new" if listed else "other"


def headings(session: Session) -> str:
    texts = session.page.locator("h1, h2").all_inner_texts()
    return " | ".join([session.page.title(), *texts])


def find_new_vehicles(session: Session) -> tuple[list[Vehicle], int]:
    """Return new vehicles in page order, and how many used ones were skipped."""
    head = headings(session)
    page_says_new = bool(re.search(r"\bnew\b", head, re.I))
    if USED_PATTERN.search(head) and not page_says_new:
        return [], 1  # the whole page is used inventory
    page_is_inventory = bool(INVENTORY_PATTERN.search(head))
    current = urldefrag(session.page.url).url

    found: dict[str, Vehicle] = {}
    used: set[str] = set()
    for listing in session.page.evaluate(LISTINGS_SCRIPT):
        url = urldefrag(listing["href"]).url
        if url == current or not same_origin(url, session.guard.origin):
            continue
        kind = classify_listing(listing, page_says_new, page_is_inventory)
        if kind == "used":
            used.add(url)
        elif kind == "new" and url not in found:
            found[url] = Vehicle(url, vehicle_title(listing))
    return [v for url, v in found.items() if url not in used], len(used)


def normalize(text: str) -> set[str]:
    filler = {"new", "brand", "view", "see", "details", "detail"}  # "2027 X Y details"
    return set(re.findall(r"[a-z0-9]+", text.lower())) - filler


def is_details_page_for(session: Session, vehicle: Vehicle) -> bool:
    """True if the current page is about this vehicle, and it is not a used one."""
    head = headings(session)
    if USED_PATTERN.search(head):
        return False
    body = session.page.locator("body").inner_text()
    if re.search(r"condition:?\s*(used|pre[\s-]?owned|certified)", body, re.I):
        return False
    subheadings = session.page.locator("h1, h2, h3").all_inner_texts()
    wanted = normalize(vehicle.title)
    named = any(wanted <= normalize(text) for text in [session.page.title(), *subheadings])
    # A page named for this vehicle that talks about price, specifications and the
    # like, or that has a form for sending an inquiry about it (in the page or in a
    # frame), is its page.
    return named and bool(
        DETAIL_PATTERN.search(body) or scan(session, vehicle.title, False))
