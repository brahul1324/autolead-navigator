"""Run the tool's own code where the page cannot tamper with it.

A page can replace JavaScript functions such as FormData or getAttribute, so code
that runs alongside the page's scripts can be lied to. This runs it in a separate
"isolated world": same document, but the browser's own untouched functions. The
element is located through the browser's debugging protocol, not by the page.
"""

from collections.abc import Iterator

from playwright.sync_api import BrowserContext, Frame, Page
from playwright.sync_api import Error as PlaywrightError

from autolead.models import Blocked

REF = "data-autolead-ref"


def walk(node: dict, path: tuple = ()) -> Iterator[tuple]:
    """Every node of the page, frames included, as the chain of nodes leading to it."""
    path = (*path, node)
    yield path
    inside = [*node.get("children", []), *node.get("shadowRoots", [])]
    if "contentDocument" in node:
        inside.append(node["contentDocument"])
    for child in inside:
        yield from walk(child, path)


def attributes(node: dict) -> dict[str, str]:
    flat = node.get("attributes", [])
    return dict(zip(flat[::2], flat[1::2], strict=False))


def open_session(context: BrowserContext, page: Page, frame: Frame | None):
    """A debugging session that can see `frame`. A frame from another site may live
    in its own browser process, and then only a session of its own can see inside."""
    if frame is not None and frame != page.main_frame:
        try:
            return context.new_cdp_session(frame)
        except PlaywrightError:
            pass  # part of the page's own process
    return context.new_cdp_session(page)


def run_isolated(
    context: BrowserContext, page: Page, ref: str | None, script: str, arg=None,
    frame: Frame | None = None,
):
    """Call `script(element, arg)` on the one element marked `ref` (or, with no ref,
    on the main page's root element). Raise Blocked if that is not possible."""
    try:
        cdp = open_session(context, page, frame)
        try:
            root = cdp.send("DOM.getDocument", {"depth": -1, "pierce": True})["root"]
            if ref is None:
                matches = [p for p in walk(root) if p[-1]["nodeName"] == "HTML"][:1]
            else:
                matches = [p for p in walk(root) if attributes(p[-1]).get(REF) == ref]
            if len(matches) != 1:
                raise Blocked("form_disappeared")
            path = matches[0]
            documents = [i for i, node in enumerate(path) if node["nodeType"] == 9]
            if documents[-1]:  # inside a frame: the node before its document owns it
                frame_id = path[documents[-1] - 1]["frameId"]
            else:
                frame_id = cdp.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
            world = cdp.send("Page.createIsolatedWorld",
                             {"frameId": frame_id, "worldName": "autolead"})
            element = cdp.send("DOM.resolveNode", {
                "backendNodeId": path[-1]["backendNodeId"],
                "executionContextId": world["executionContextId"]})
            answer = cdp.send("Runtime.callFunctionOn", {
                "objectId": element["object"]["objectId"],
                "functionDeclaration": f"function (arg) {{ return ({script})(this, arg); }}",
                "arguments": [{"value": arg}],
                "returnByValue": True,
            })
        finally:
            cdp.detach()
    except (PlaywrightError, KeyError, IndexError):
        raise Blocked("form_could_not_be_inspected") from None
    if "exceptionDetails" in answer:
        raise Blocked("form_could_not_be_inspected")
    return answer["result"].get("value")
