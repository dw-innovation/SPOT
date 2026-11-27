"""The steps of the browser smoke run (e2e/browser.py), in the order a user takes them.

Each step checks what the user sees; the sentences are invented and the areas are in the local
extracts (Köln, Bonn) or recorded with `python -m e2e geocode` (Athens, Greece)."""

from __future__ import annotations

FRONTEND = "http://127.0.0.1:5814"
RESULT_PATHS = ".leaflet-points-pane path, .leaflet-polygons-pane path, .leaflet-lineStrings-pane path"

# What ends a search in the panel: a result note, the "no results" notice, or an error dialog.
SEARCH_DONE = """() => {
  const text = document.body.innerText;
  if (document.querySelector('[role=status]') && /Found /.test(text)) return 'results';
  if (/No results in the search area/.test(text)) return 'empty';
  if (document.querySelector('[role=dialog]')) return 'dialog';
  if (/Select the search area/.test(text)) return 'picker';
  return false;
}"""


def shot(page, report, name: str) -> None:
    page.screenshot(path=str(report.folder / f"{name}.png"))


def sign_in(page, context, report) -> None:
    csrf = context.request.get(f"{FRONTEND}/api/auth/csrf").json()["csrfToken"]
    response = context.request.post(f"{FRONTEND}/api/auth/callback/test-sign-in",
                                    form={"csrfToken": csrf, "json": "true", "callbackUrl": FRONTEND})
    session = context.request.get(f"{FRONTEND}/api/auth/session").json()
    report.check("test sign-in", response.ok and (session.get("user") or {}).get("name") == "e2e-test",
                 f"status {response.status}")


def consent(page, context, report) -> None:
    """Before the first message: the AI notice and the storing question, with no way to search
    until it is answered; the run declines (the logging decision of 27 Nov 2026)."""
    question = page.get_by_text("May SPOT store what you type?").first
    question.wait_for(timeout=60_000)
    notice = page.get_by_text("is an AI system").first.is_visible()
    blocked = page.get_by_role("button", name="Search").first.is_disabled()
    report.check("AI notice and the storing question before the first message", notice and blocked,
                 f"notice {notice}, search blocked {blocked}")
    page.get_by_role("button", name="No, do not store it").first.click()
    page.wait_for_timeout(1000)
    stored = context.request.get(f"{FRONTEND}/api/consent").json()
    report.check("the answer is stored, and the question is gone",
                 stored.get("agreed") is False and not question.is_visible(), str(stored))


BUSY = "() => /Analyzing your search|Querying OpenStreetMap/.test(document.body.innerText)"


def wait_done(page, seconds: float = 120) -> str:
    """How the search ended. The area step shows briefly also when there is only one candidate
    (it continues by itself), so "picker" counts only when it stays."""
    while True:
        page.wait_for_function(f"() => !({BUSY})()", timeout=seconds * 1000)
        state = page.wait_for_function(SEARCH_DONE, timeout=seconds * 1000).json_value()
        if state != "picker":
            page.wait_for_timeout(1000)
            if page.evaluate(BUSY):
                continue
            return state
        page.wait_for_timeout(2500)
        if page.evaluate(SEARCH_DONE) == "picker":
            return "picker"


def send(page, sentence: str, follow_up: bool = False) -> str:
    box = page.get_by_placeholder("Refine your search" if follow_up else "Describe your search")
    box.fill(sentence)
    box.press("Enter")
    try:  # the search starts: the status bar says so (or a step that needs the user shows)
        page.wait_for_function(f"() => ({BUSY})() || /Select the search area/.test(document.body.innerText)",
                               timeout=15_000)
    except Exception:
        pass
    return wait_done(page)


def result_count(page) -> int:
    return page.locator(RESULT_PATHS).count()


def fill_colours(page) -> list[str]:
    return page.eval_on_selector_all(
        ".leaflet-points-pane path", "els => [...new Set(els.map(e => e.getAttribute('fill')))]")


def note(page) -> str:
    status = page.locator("[role=status]").filter(has_text="Found ")
    return status.first.inner_text() if status.count() else ""


def security_headers(page, report) -> None:
    response = page.goto(FRONTEND)
    headers = response.headers if response else {}
    report.check("FE23 security headers on the page",
                 headers.get("x-frame-options") == "DENY" and headers.get("x-content-type-options") == "nosniff",
                 f"x-frame-options={headers.get('x-frame-options')}")


def truncated_search(page, report) -> None:
    """CAP-bug2, TF dots: a search with more than 500 results in one set."""
    state = send(page, "all restaurants in Köln")
    shot(page, report, "02-restaurants-koeln")
    text = note(page)
    report.check("search ran to results", state == "results", state)
    report.check("CAP-bug2 result count shown", "Found" in text, text.split("\n")[0][:120])
    report.check("CAP-bug2 cut at 500 said", "only the first 500" in text, text.replace("\n", " ")[:160])
    count = result_count(page)
    report.check("TF dots drawn", count > 0, f"{count} features on the map")
    colours = fill_colours(page)
    report.check("FE26/TF every dot has a colour", bool(colours) and all(c and c != "undefined" for c in colours),
                 ", ".join(map(str, colours)))


def zoom(page, direction: str) -> None:
    """The map's zoom button, or Leaflet's keyboard zoom where the button has no label (before
    FE29)."""
    button = page.get_by_label(f"Zoom {direction}")
    if button.count():
        button.click()
    else:
        page.locator(".leaflet-container").focus()
        page.keyboard.press("Equal" if direction == "in" else "Minus")


def zoom_keeps_layer(page, report) -> None:
    """FE14: zooming within a step keeps the layer; dots stay after every step."""
    survived, counts = 0, []
    for _ in range(3):
        page.eval_on_selector(RESULT_PATHS, "el => el.setAttribute('data-smoke', 'kept')")
        zoom(page, "in")
        page.wait_for_timeout(1500)
        survived += page.locator("[data-smoke=kept]").count() > 0
        counts.append(result_count(page))
    report.check("FE14 layer kept within a zoom step", survived >= 2, f"{survived} of 3 zoom steps kept it")
    report.check("TF dots stay while zooming", all(c > 0 for c in counts), f"features after each step: {counts}")
    for _ in range(3):
        zoom(page, "out")
        page.wait_for_timeout(800)


def google_link(page, report) -> None:
    """TF: the Google link of a named result searches for the place."""
    page.locator(".leaflet-points-pane path").first.click(force=True)
    page.get_by_role("button", name="Google", exact=True).wait_for()
    page.evaluate("() => { window.__opened = []; window.open = (url) => { window.__opened.push(url); return null; }; }")
    page.get_by_role("button", name="Google", exact=True).click()
    url = (page.evaluate("() => window.__opened") or [""])[0]
    report.check("TF Google link opens the place", url.startswith("https://www.google.com/maps/search/"), url[:120])
    # the popup can lie partly outside the window (a point at the map edge): click it in the page
    page.locator(".leaflet-popup-close-button").evaluate("el => el.click()")


def follow_up(page, report) -> None:
    """A follow-up turn adds an object with a new name: its dots get a colour of their own."""
    state = send(page, "only those within 100 m of a pharmacy", follow_up=True)
    shot(page, report, "03-follow-up")
    report.check("follow-up ran", state in ("results", "empty"), state)
    if state == "results":
        colours = page.eval_on_selector_all(
            RESULT_PATHS, "els => [...new Set(els.map(e => e.getAttribute('fill')))]")
        sets = note(page).count(",") + note(page).count(" and ") + 1
        report.check("TF each set of the follow-up has its own colour",
                     len(colours) >= sets and all(c and c != "undefined" for c in colours),
                     f"{sets} sets, colours {', '.join(map(str, colours))}")
    popups = page.locator(".leaflet-popup").count()
    report.check("no stale popup after the results changed", popups == 0, f"{popups} popups")


def new_search(page) -> None:
    page.get_by_role("button", name="New search").click()
    page.wait_for_timeout(500)


def area_picker(page, report) -> None:
    """TF+SG-G5: several places of one name are offered; the picked one is outlined."""
    state = send(page, "cafes within 200 m of a pharmacy in Bonn")
    shot(page, report, "04-bonn-picker")
    text = page.inner_text("body")
    report.check("SG-G5 several candidates offered", state == "picker" and "places match this name" in text,
                 state)
    outline = page.locator(".leaflet-overlay-pane path").count()
    report.check("SG-G5 the picked area is outlined before the search", outline > 0, f"{outline} outline paths")
    if state == "picker":
        page.get_by_role("button", name="Continue").click()
        state = wait_done(page)
    report.check("Bonn search ran to results", state == "results", state)


def athens(page, report, asked) -> None:
    """TF+SG-G5: "Athens, Greece" (a point in Nominatim) gives the municipality, not Georgia."""
    before = len(asked)
    state = send(page, "a mall near a park in Athens, Greece")
    shot(page, report, "05-athens")
    lookups = [a for a in asked[before:]]
    second = any("Municipality+of+Athens" in a or "Municipality%20of%20Athens" in a for a in lookups)
    report.check("TF Athens, Greece looked up again by its municipality", second, f"{len(lookups)} lookups")
    report.check("TF Athens, Greece has an area (no geocoding error)", state in ("results", "empty"), state)


def unknown_share_link(page, report) -> None:
    response = page.goto(f"{FRONTEND}/no-such-shared-search")
    text = page.inner_text("body")
    report.check("FE27 unknown share link says so", (response.status if response else 0) == 404
                 and "This link leads nowhere" in text, f"status {response.status if response else '-'}")


def run_all(page, context, report, asked) -> None:
    steps = [
        lambda: sign_in(page, context, report),
        lambda: security_headers(page, report),
        lambda: (page.wait_for_timeout(2000), shot(page, report, "01-start")),
        lambda: consent(page, context, report),
        lambda: truncated_search(page, report),
        lambda: zoom_keeps_layer(page, report),
        lambda: google_link(page, report),
        lambda: follow_up(page, report),
        lambda: new_search(page),
        lambda: area_picker(page, report),
        lambda: new_search(page),
        lambda: athens(page, report, asked),
        lambda: unknown_share_link(page, report),
    ]
    for number, step in enumerate(steps, 1):
        try:
            step()
        except Exception as error:  # record it and go on with the next step
            report.check(f"step {number} ran", False, f"{type(error).__name__}: {str(error)[:200]}")
            page.screenshot(path=str(report.folder / f"error-step{number}.png"))
            page.keyboard.press("Escape")
