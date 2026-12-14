"""Find the new-vehicle inventory page, starting from the homepage.

Rules are generic: they look at link wording and page content, never at
particular dealerships or addresses.
"""

import re
import time
from urllib.parse import urldefrag, urlsplit

from playwright.sync_api import Error as PlaywrightError

from autolead.browser import Session
from autolead.models import Blocked, Candidate, NotFound, Vehicle
from autolead.safety import detect_block, same_origin
from autolead.vehicles import USED_PATTERN, find_new_vehicles

MAX_CANDIDATES = 5
MIN_SCORE = 3
MAX_INVENTORY_PAGES = 10  # pages opened while looking, across all levels
MAX_RESULT_PAGES = 3  # how far "Next page" is followed

NEXT_PATTERN = re.compile(r"(next|next page)( ?[›»→>])?|[›»→]", re.I)

LINK_WORDS = {
    "new": 5,
    "inventory": 3,
    "vehicles": 3,
    "cars": 3,
    "models": 3,
    "showroom": 3,
    "stock": 3,
    "trucks": 2,
    "suvs": 2,
    "shop": 1,
    "browse": 1,
}

UNWANTED_WORDS = {
    "service", "parts", "finance", "financing", "news", "newsletter", "about",
    "contact", "careers", "specials", "blog", "trade", "login", "account",
}

EMPTY_PATTERN = re.compile(
    r"no (new )?(vehicles|cars|inventory|results|matches)\b[^.\n]{0,40}"
    r"(available|found|in stock|match)|\b0 (new )?(vehicles|cars|results)\b",
    re.I,
)

LINKS_SCRIPT = """
() => Array.from(document.querySelectorAll('a[href]')).map(a => ({
    href: a.href,
    text: (a.textContent || '').trim(),
    label: [a.getAttribute('aria-label'), a.getAttribute('title')].filter(Boolean).join(' '),
    rel: a.getAttribute('rel') || '',
}))
"""

# Buttons that open menus, excluding anything that belongs to a form.
MENU_BUTTONS = (
    'button[aria-expanded="false"]:not(form button), '
    'button[aria-haspopup]:not([aria-expanded="true"]):not(form button)'
)


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


def score_link(text: str, url: str) -> int | None:
    """Score how likely a link leads to new inventory. None means never follow it."""
    path = urlsplit(url).path
    if USED_PATTERN.search(f"{text} {path.replace('-', ' ').replace('_', ' ')}"):
        return None
    text_words, path_words = words(text), words(path)
    score = sum(value for word, value in LINK_WORDS.items() if word in text_words)
    score += sum(value // 2 for word, value in LINK_WORDS.items() if word in path_words)
    if UNWANTED_WORDS & text_words:
        score -= 10
    elif UNWANTED_WORDS & path_words:
        score -= 4
    return score


def rank_links(links: list[dict], session: Session) -> list[Candidate]:
    current = urldefrag(session.page.url).url
    best: dict[str, Candidate] = {}
    for link in links:
        url = urldefrag(link["href"]).url
        if url == current or not same_origin(url, session.guard.origin):
            continue
        text = f"{link['text']} {link['label']}".strip()
        score = score_link(text, url)
        if score is None or score < MIN_SCORE:
            continue
        if url not in best or score > best[url].score:
            best[url] = Candidate(url, text, score)
    # sorted() is stable, so equal scores keep page order and runs are repeatable.
    return sorted(best.values(), key=lambda c: -c.score)[:MAX_CANDIDATES]


def next_page(session: Session) -> str | None:
    """The address of the following page of results, if the page offers one."""
    current = urldefrag(session.page.url).url
    for link in session.page.evaluate(LINKS_SCRIPT):
        url = urldefrag(link["href"]).url
        if url == current or not same_origin(url, session.guard.origin):
            continue
        text = " ".join((link["text"] or link["label"]).split())
        if "next" in link["rel"].lower().split() or NEXT_PATTERN.fullmatch(text):
            return url
    return None


def new_sections(session: Session) -> list[Candidate]:
    """Links on an inventory page that lead further towards NEW vehicles."""
    links = rank_links(session.page.evaluate(LINKS_SCRIPT), session)
    return [c for c in links if "new" in words(f"{c.text} {urlsplit(c.url).path}")]


def open_menus(session: Session) -> None:
    """Click menu buttons, for menus whose links only exist once opened."""
    buttons = session.page.locator(MENU_BUTTONS)
    handles = buttons.element_handles()[:5]
    for handle in handles:
        try:
            handle.click(timeout=1000)
        except PlaywrightError:
            pass  # hidden or covered: skip it
    if handles:
        session.pause()


def find_candidates(session: Session) -> list[Candidate]:
    """Wait for the homepage to offer inventory links."""
    deadline = time.monotonic() + session.config.content_wait_s
    menus_opened = False
    while True:
        session.check_time()
        candidates = rank_links(session.page.evaluate(LINKS_SCRIPT), session)
        if candidates:
            return candidates
        if not menus_opened:
            open_menus(session)
            menus_opened = True
        elif time.monotonic() > deadline:
            return []
        else:
            session.pause()


def read_inventory(session: Session) -> tuple[list[Vehicle], str]:
    """Wait for vehicles to appear. Returns (vehicles, why there are none)."""
    deadline = time.monotonic() + session.config.content_wait_s
    while True:
        session.check_time()
        vehicles, used_count = find_new_vehicles(session)
        if vehicles:
            return vehicles, ""
        body = session.page.locator("body").inner_text()
        if EMPTY_PATTERN.search(body):
            return [], "empty_inventory"
        if time.monotonic() > deadline:
            return [], "no_new_vehicles" if used_count else "no_vehicles_on_page"
        session.pause()


def find_inventory(session: Session, homepage: str) -> tuple[str, list[Vehicle]]:
    """Return the inventory page address and the new vehicles listed on it."""
    status = session.goto(homepage)
    check_page(session, status)
    if status >= 400:
        raise NotFound(f"homepage_http_{status}")

    candidates = find_candidates(session)
    if not candidates:
        raise NotFound("no_inventory_link")

    session.trace.event("inventory_candidates", candidates=[
        {"text": c.text, "url": c.url, "score": c.score} for c in candidates])
    reasons = []
    # (link, how many sections below the homepage, which page of results)
    queue = [(candidate, 0, 1) for candidate in candidates]
    opened = {urldefrag(session.page.url).url}
    while queue and len(opened) <= MAX_INVENTORY_PAGES:
        candidate, depth, number = queue.pop(0)
        if candidate.url in opened:
            continue
        opened.add(candidate.url)
        status = session.goto(candidate.url)
        check_page(session, status)
        if status >= 400:
            reasons.append(f"inventory_http_{status}")
            session.trace.event("inventory_candidate_rejected", url=candidate.url,
                                reason=reasons[-1])
            continue
        vehicles, reason = read_inventory(session)
        check_page(session)  # a challenge may appear after scripts run
        if vehicles:
            session.trace.event(
                "inventory_selected", url=session.page.url, score=candidate.score,
                why="highest-scoring link that lists new vehicles", new_vehicles=len(vehicles))
            return session.page.url, vehicles
        reasons.append(reason)
        session.trace.event("inventory_candidate_rejected", url=candidate.url, reason=reason)
        # Look closer before trying the next link: a "new" section, then page 2.
        closer = [(c, 1, 1) for c in new_sections(session)] if depth == 0 else []
        following = next_page(session) if number < MAX_RESULT_PAGES else None
        if following and reason != "empty_inventory":
            closer.append((Candidate(following, "next page", candidate.score), depth, number + 1))
        queue = closer + queue

    # Report the most informative reason.
    for reason in ("empty_inventory", "no_new_vehicles"):
        if reason in reasons:
            raise NotFound(reason)
    raise NotFound(reasons[0])


def check_page(session: Session, status: int | None = None) -> None:
    reason = detect_block(session.page, status)
    if reason:
        raise Blocked(reason)
