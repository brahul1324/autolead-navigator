"""Find the vehicle inquiry form. Nothing is typed here.

Forms are judged by what they mean (fields, headings, button wording), never by
particular site names, addresses or selectors.
"""

import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Frame

from autolead.browser import Session
from autolead.filling import classify_field
from autolead.models import Blocked, NotFound
from autolead.trusted import run_isolated

MIN_SCORE = 7
AMBIGUITY_MARGIN = 2  # the best form must beat the next by at least this much
MAX_OPENERS = 3

EXCLUSIONS = {
    "newsletter": r"newsletter|subscri(be|ption)|mailing list|sign ?up for",
    "login": r"\blog ?in\b|\bsign ?in\b|\bregister\b|password",
    "finance": r"financ|\bcredit\b|pre ?qualif|pre ?approv|\bloan\b|apply now|payment calc",
    "service": r"\bservice\b|appointment|repair|maintenance|\bparts\b|\brecall\b",
    "search": r"\bsearch\b|\bfilter\b",
    "careers": r"\bcareers?\b|\bjob\b|employment|\bresume\b",
    "trade_in": r"trade ?in|value your",
}

INQUIRY_PATTERN = re.compile(
    r"inquir|enquir|availab|request (more )?(info|information|details|a quote)|get (a |your )?quote"
    r"|ask (about|a question|us)|contact (us|dealer|sales|the dealer)|interested|test drive"
    r"|more info|send (a )?message",
    re.I,
)

OPENER_PATTERN = re.compile(
    r"check availability|availability|request (more )?(info|information|details|a quote)"
    r"|get (a |your |e-?)?(quote|price)|contact (us|dealer|sales)|inquire|enquire"
    r"|ask (about|a question|us)|more info|i'?m interested",
    re.I,
)

# Buttons and in-page links only; never anything inside a form.
OPENER_SELECTOR = 'button:not(form button), [role="button"]:not(form *), a[href^="#"]:not(form a)'

FORMS_SCRIPT = r"""
() => {
    const clean = s => (s || '').replace(/\s+/g, ' ').trim();
    const attr = (el, name) => el.getAttribute(name) || '';
    const byIds = ids => clean(ids.split(/\s+/)
        .map(id => (id && document.getElementById(id)?.textContent) || '').join(' '));
    const visible = el => {
        for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
            const style = getComputedStyle(node);
            if (style.display === 'none' || style.opacity === '0') return false;
        }
        const box = el.getBoundingClientRect();
        return getComputedStyle(el).visibility !== 'hidden'
            && box.width > 1 && box.height > 1
            && box.right + window.scrollX > 0 && box.bottom + window.scrollY > 0;
    };
    const labelText = control => clean(Array.from(control.labels || []).map(label => {
        const copy = label.cloneNode(true);
        copy.querySelectorAll('input, select, textarea').forEach(x => x.remove());
        return copy.textContent;
    }).join(' '));
    const resolve = url => new URL(url || location.href, document.baseURI).href;

    const forms = Array.from(document.querySelectorAll('form, [role="form"]'))
        .filter(f => !f.parentElement.closest('form, [role="form"]'));

    return forms.map((form, formIndex) => {
        const fields = Array.from(form.querySelectorAll('input, select, textarea'))
            .filter(c => !['hidden', 'submit', 'button', 'image', 'reset'].includes(c.type))
            .map((control, index) => {
                const ref = `f${formIndex}-${index}`;
                control.setAttribute('data-autolead-ref', ref);
                const label = labelText(control);
                return {
                    ref,
                    tag: control.tagName.toLowerCase(),
                    type: attr(control, 'type').toLowerCase(),
                    autocomplete: attr(control, 'autocomplete').toLowerCase(),
                    label,
                    aria: clean(attr(control, 'aria-label') + ' '
                        + byIds(attr(control, 'aria-labelledby'))),
                    name: attr(control, 'name'),
                    id: attr(control, 'id'),
                    placeholder: attr(control, 'placeholder'),
                    required: control.required || attr(control, 'aria-required') === 'true'
                        || /\*\s*$/.test(label),
                    visible: visible(control),
                    enabled: !control.disabled && !control.readOnly,
                    checked: !!control.checked,
                    options: control.tagName === 'SELECT'
                        ? Array.from(control.options).filter(o => !o.disabled)
                            .map(o => ({value: o.value, text: clean(o.textContent)}))
                        : [],
                };
            });

        const buttons = Array.from(form.querySelectorAll(
            'button, input[type="submit"], input[type="button"], input[type="image"]'));
        const headings = Array.from(form.querySelectorAll('h1, h2, h3, h4, h5, h6, legend'));
        const previous = form.previousElementSibling;
        if (previous && /^H[1-6]$/.test(previous.tagName)) headings.push(previous);
        const wrapper = form.parentElement;
        if (!headings.length && !['BODY', 'MAIN'].includes(wrapper.tagName)
                && wrapper.querySelectorAll('form').length === 1) {
            headings.push(...wrapper.querySelectorAll('h1, h2, h3, h4'));
        }

        return {
            fields,
            headings: clean(headings.map(h => h.textContent).join(' ')),
            buttons: clean(buttons.map(b => b.textContent || b.value || attr(b, 'alt')).join(' ')),
            identity: clean([attr(form, 'aria-label'), byIds(attr(form, 'aria-labelledby')),
                attr(form, 'id'), attr(form, 'class'), attr(form, 'name')].join(' ')),
            destinations: [resolve(attr(form, 'action')),
                ...buttons.filter(b => b.hasAttribute('formaction'))
                    .map(b => resolve(attr(b, 'formaction')))],
            search: !!form.closest('[role="search"]'),
            dialog: !!form.closest('dialog, [role="dialog"], [aria-modal="true"]'),
        };
    });
}
"""


@dataclass
class InquiryForm:
    frame: Frame
    location: str  # inline, modal or iframe
    score: int
    fields: list[dict]  # visible, usable controls
    destinations: list[str]


def spaced(text: str) -> str:
    """Turn camelCase, snake_case and paths into separate words."""
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)
    return re.sub(r"[_\-/.]+", " ", text)


def score_form(data: dict, vehicle_title: str = "") -> tuple[int, str | None]:
    """Return (score, why excluded). Excluded or weak forms score 0."""
    paths = " ".join(urlsplit(url).path.rsplit("/", 2)[-1] for url in data["destinations"])
    about = spaced(f"{data['identity']} {data['headings']} {data['buttons']} {paths}")
    fields = [f for f in data["fields"] if f["visible"] and f["enabled"]]

    if data["search"] or any(f["type"] == "search" for f in fields):
        return 0, "search"
    if any(f["type"] == "password" for f in fields):
        return 0, "login"
    for name, pattern in EXCLUSIONS.items():
        if re.search(pattern, about, re.I):
            return 0, name

    roles = {classify_field(f) for f in fields}
    has_contact = bool(roles & {"email", "phone"})
    has_name = bool(roles & {"first_name", "last_name", "full_name"})
    if not (has_contact and (has_name or "message" in roles)):
        return 0, "not_a_contact_form"

    score = 3 * ("email" in roles) + 2 * ("phone" in roles) + 2 * has_name
    score += 2 * ("message" in roles)
    if INQUIRY_PATTERN.search(about):
        score += 3
    model = {w for w in re.findall(r"[a-z]{3,}", vehicle_title.lower()) if w != "new"}
    if model and model <= set(re.findall(r"[a-z]{3,}", about.lower())):
        score += 2  # the form names this vehicle
    return (score, None) if score >= MIN_SCORE else (0, "low_score")


def scan(session: Session, vehicle_title: str, opened: bool) -> list[InquiryForm]:
    """Score every visible form in the page and its same-origin frames."""
    found = []
    main = session.page.main_frame
    for frame in session.page.frames:
        if frame != main and not session.guard.allows(frame.url):
            continue  # frames of other origins are never read or filled, unless authorized
        try:
            forms = frame.evaluate(FORMS_SCRIPT)
        except PlaywrightError:
            continue  # still loading, or gone
        for data in forms:
            score, _ = score_form(data, vehicle_title)
            if not score:
                continue
            location = "iframe" if frame != main else (
                "modal" if data["dialog"] or opened else "inline")
            fields = [f for f in data["fields"] if f["visible"] and f["enabled"]]
            found.append(InquiryForm(frame, location, score, fields, data["destinations"]))
    return sorted(found, key=lambda form: -form.score)


def choose(session: Session, forms: list[InquiryForm]) -> InquiryForm:
    """Pick one clear, safe winner or stop."""
    safe = [f for f in forms if all(session.guard.allows(u) for u in f.destinations)]
    if not safe:
        raise Blocked("form_sends_to_other_origin")
    if len(safe) > 1 and safe[0].score - safe[1].score < AMBIGUITY_MARGIN:
        raise NotFound("ambiguous_inquiry_form")
    return safe[0]


def trusted_form(session: Session, form: InquiryForm, vehicle_title: str) -> InquiryForm:
    """Read the chosen form again in an isolated world, and use only that reading.

    The first scan runs alongside the page's scripts, which could misreport a
    label, a consent box or the destination. It is used to FIND the form, never
    to decide what may be typed or sent.
    """
    ref = form.fields[0]["ref"]
    forms = run_isolated(
        session.context, session.page, ref, f"() => ({FORMS_SCRIPT})()", frame=form.frame)
    data = next((d for d in forms if any(f["ref"] == ref for f in d["fields"])), None)
    if data is None or not score_form(data, vehicle_title)[0]:
        raise Blocked("form_inspection_mismatch")
    fields = [f for f in data["fields"] if f["visible"] and f["enabled"]]
    checked = InquiryForm(form.frame, form.location, form.score, fields, data["destinations"])
    return choose(session, [checked])  # the destination is checked again


def click_opener(session: Session, tried: set[str]) -> bool:
    """Click one not-yet-tried button that looks like it opens an inquiry form."""
    for handle in session.page.locator(OPENER_SELECTOR).element_handles():
        try:
            label = handle.inner_text() or handle.get_attribute("aria-label") or ""
            text = " ".join(label.split())
            if text in tried or not OPENER_PATTERN.search(text) or not handle.is_visible():
                continue
            tried.add(text)
            handle.click(timeout=1000)
            return True
        except PlaywrightError:
            continue
    return False


def find_inquiry_form(session: Session, vehicle_title: str) -> InquiryForm:
    """Look for a visible form; if none, try opening a pop-up. Waits for slow content."""
    deadline = time.monotonic() + session.config.content_wait_s
    openers_after = time.monotonic() + min(1.0, session.config.content_wait_s / 2)
    tried: set[str] = set()
    while True:
        session.check_time()
        if scan(session, vehicle_title, bool(tried)):
            session.pause(500)  # let any competing form finish loading
            forms = scan(session, vehicle_title, bool(tried))
            if forms:
                return choose(session, forms)
        if time.monotonic() >= openers_after and len(tried) < MAX_OPENERS:
            if click_opener(session, tried):
                deadline = max(deadline, time.monotonic() + 2.0)
                session.pause(400)
                continue
        if time.monotonic() >= deadline:
            break
        session.pause()

    sources = session.page.locator("iframe[src]").evaluate_all("frames => frames.map(f => f.src)")
    if any(s.startswith("http") and not session.guard.allows(s) for s in sources):
        raise NotFound("no_inquiry_form_cross_origin_frame_present")
    raise NotFound("no_inquiry_form")
