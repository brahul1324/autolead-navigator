"""Switch the page's JavaScript off, so that only the browser itself can submit.

Looking at a request cannot show who made it: a page script can copy the exact
content and headers of a real submission. So before the tool verifies the form,
the page's scripts are switched off. After that:

  - timers, event handlers and script-made requests from the page do not run;
  - a background worker keeps running, but a worker cannot make a "navigation"
    request, and only a navigation can use the submission permit;
  - clicking the button makes Chromium submit the form itself.

A form that RELIES on a script to submit cannot be supported this way, and is
refused (see `script_handlers`).
"""

from playwright.sync_api import CDPSession, Page
from playwright.sync_api import Error as PlaywrightError

from autolead.models import Blocked

# True if the page can still run code: does an event handler fire?
SCRIPTS_RUN = """() => {
    const target = new EventTarget();
    let ran = false;
    target.addEventListener('probe', () => { ran = true; });
    target.dispatchEvent(new Event('probe'));
    return ran;
}"""

# The same question, asked from the isolated world (trusted.py), so that functions
# replaced by the page cannot fake the answer: does an HTML-attribute handler run?
INLINE_HANDLER_RUNS = """() => {
    const probe = document.createElement('div');
    probe.setAttribute('onclick', 'return false');
    return !probe.dispatchEvent(new MouseEvent('click', {cancelable: true}));
}"""

# A handler for these anywhere around the form can replace or change the submission.
FORM_EVENTS = frozenset({"submit", "formdata"})
# Outside the form, a click handler may be what validates, records consent or sends.
OUTER_EVENTS = FORM_EVENTS | {"click"}
# Playwright may put one click listener of its own on `window`, and always adds a
# listener for this event along with it. That one is not the page's.
OWN_LISTENER_SIGN = "__playwright_global_listeners_check__"
# On the form or its button, a handler for these can too.
BUTTON_EVENTS = FORM_EVENTS | {
    "click", "dblclick", "auxclick", "mousedown", "mouseup", "pointerdown", "pointerup",
    "touchstart", "touchend", "keydown", "keypress", "keyup",
}


def freeze_scripts(context, page: Page) -> CDPSession:
    """Switch scripts off in the page and prove it. There is deliberately no undo.

    The returned session must be kept: closing it would switch scripts back on.
    """
    try:
        for other in context.pages:
            if other != page:
                other.close()  # a pop-up's own scripts could act on this page
        cdp = context.new_cdp_session(page)
        cdp.send("Emulation.setScriptExecutionDisabled", {"value": True})
        still_running = any(frame.evaluate(SCRIPTS_RUN) for frame in page.frames)
    except PlaywrightError:
        raise Blocked("page_scripts_not_frozen") from None
    if still_running:
        raise Blocked("page_scripts_not_frozen")
    return cdp


def _find(node: dict, marker: str, path: list) -> list | None:
    """The chain of DOM nodes from the top document down to the marked element."""
    path = [*path, node]
    if marker in node.get("attributes", [])[::2]:
        return path
    inside = [*node.get("children", []), *node.get("shadowRoots", [])]
    if "contentDocument" in node:
        inside.append(node["contentDocument"])
    for child in inside:
        if found := _find(child, marker, path):
            return found
    return None


def _subtree(node: dict):
    for child in node.get("children", []):
        yield child
        yield from _subtree(child)


def _window(cdp: CDPSession, frame_id: str | None) -> str:
    """The `window` object of the main page, or of the frame with this ID."""
    options = {"expression": "globalThis"}
    if frame_id:
        contexts: list[dict] = []
        cdp.on("Runtime.executionContextCreated", lambda e: contexts.append(e["context"]))
        cdp.send("Runtime.enable")
        cdp.send("Runtime.disable")
        options["contextId"] = next(
            c["id"] for c in contexts
            if c["auxData"].get("frameId") == frame_id and c["auxData"].get("isDefault"))
    return cdp.send("Runtime.evaluate", options)["result"]["objectId"]


def _listeners(cdp: CDPSession, object_id: str) -> list[str]:
    found = cdp.send("DOMDebugger.getEventListeners", {"objectId": object_id})
    return [listener["type"] for listener in found["listeners"]]


def _window_handlers(listeners: list[str]) -> set[str]:
    """The page's own listeners on `window` that matter."""
    found = set(listeners) & OUTER_EVENTS
    if listeners.count("click") <= listeners.count(OWN_LISTENER_SIGN):
        found.discard("click")
    return found


def script_handlers(cdp: CDPSession, marker: str) -> list[str]:
    """Scripts that would take part in submitting with the button carrying `marker`.

    Asks the browser rather than the page. Handlers written as HTML attributes are
    read from the attributes, because the browser does not list them once scripts
    are off. Any click handler on an outer element, the document or the window
    counts, even a harmless one: what it does cannot be known. Delegated handlers
    for other events (such as "pointerdown") are NOT detected.
    """
    try:
        root = cdp.send("DOM.getDocument", {"depth": -1, "pierce": True})["root"]
        path = _find(root, marker, [])
        if not path:
            raise Blocked("submit_button_not_found")
        start = max(i for i, node in enumerate(path) if node["nodeType"] == 9)
        frame_id = path[start - 1].get("frameId") if start else None
        chain = path[start:]
        form_at = next((i for i, n in enumerate(chain) if n["nodeName"] == "FORM"), len(chain) - 1)
        checks = [(node, BUTTON_EVENTS if i >= form_at else OUTER_EVENTS)
                  for i, node in enumerate(chain)]
        checks += [(node, BUTTON_EVENTS) for node in _subtree(chain[-1]) if node["nodeType"] == 1]

        on_window = _window_handlers(_listeners(cdp, _window(cdp, frame_id)))
        found = [f"{kind} on window" for kind in on_window]
        for node, events in checks:
            target = cdp.send("DOM.resolveNode", {"backendNodeId": node["backendNodeId"]})
            attributes = {name[2:] for name in node.get("attributes", [])[::2]
                          if name.startswith("on")}
            kinds = (set(_listeners(cdp, target["object"]["objectId"])) | attributes) & events
            found += [f"{kind} on {node['nodeName'].lower()}" for kind in kinds]
    except (PlaywrightError, KeyError, StopIteration):
        raise Blocked("form_scripts_could_not_be_checked") from None
    return sorted(found)
