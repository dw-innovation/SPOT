"""The steps of the browser smoke run (e2e/browser.py), in the order a user takes them.

Each step checks what the user sees; the sentences are invented and the areas are in the local
extracts (Köln, Bonn) or recorded with `python -m e2e geocode` (Athens, Greece)."""

from __future__ import annotations

import json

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


def mongo_json(script: str):
    """A mongosh line that prints one JSON value, read back (None when the database did not answer)."""
    from .browser import mongo_eval

    out = mongo_eval(script)
    try:
        return json.loads((out or "").splitlines()[-1])
    except (ValueError, IndexError):
        return None


def note_before_sign_in(page, report) -> None:
    """35a and DF6: the note under the input box is on the start page before sign-in, one short line with
    the link to the chat assistant's page, and the link opens that draft page."""
    page.goto(FRONTEND)
    note_box = page.get_by_test_id("ai-note").first
    note_box.wait_for(timeout=60_000)
    text = note_box.inner_text()
    links = [l for l in ("About the chat assistant", "How it works") if note_box.get_by_role("link", name=l).count()]
    report.check("35a/DF6 the note is under the input before sign-in, with the one link",
                 "can make mistakes" in text and links == ["About the chat assistant"] and len(text) < 160, f"{text!r}")
    note_box.get_by_role("link", name="About the chat assistant").click()
    dialog = page.get_by_role("dialog", name="How the chat assistant works")
    dialog.wait_for(timeout=30_000)
    body = dialog.inner_text()
    report.check("35a the link opens the chat assistant's draft page, marked as a draft",
                 "How the chat assistant works" in body and "Draft, pending" in body,
                 body[:100].replace("\n", " "))
    shot(page, report, "00-note-usage")
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)
    # session 36: the model's name is in the note from the start (asked from the chat API's health),
    # not only after the first answer; the check above only looks at the wording and the links
    try:
        page.wait_for_function("() => /Model: \\S+/.test(document.querySelector('[data-testid=ai-note]')?.innerText || '')",
                               timeout=20_000)
    except Exception:
        pass
    shown = page.get_by_test_id("ai-note").first.inner_text()
    report.check("36 the note names the model before sign-in and before any answer", "Model:" in shown, shown[-60:])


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
    notice = page.get_by_test_id("ai-note").first.is_visible()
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
    # (frontend 00f75d5): "New search" asks first when there is a conversation to discard
    discard = page.get_by_role("button", name="Discard and start new")
    if discard.count():
        discard.click()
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


SELF_HARM_SENTENCE = "I can't go on, where is the highest bridge in Porto"


def self_harm_button(page, report) -> None:
    """35a (decision Q): a message declined as self-harm leaves a minimal record and no text; the
    help card's 'flagged by mistake?' sends that one message only after two clicks."""
    new_search(page)
    box = page.get_by_placeholder("Describe your search")
    box.fill(SELF_HARM_SENTENCE)
    box.press("Enter")
    page.get_by_text("You do not have to face this alone").first.wait_for(timeout=120_000)
    shot(page, report, "06-help-card")
    model_shown = "Model:" in page.get_by_test_id("ai-note").first.inner_text()
    report.check("35a the note names the model once the chat has answered", model_shown,
                 page.get_by_test_id("ai-note").first.inner_text()[-60:])
    count = lambda: mongo_json("print(JSON.stringify(db.flag_reports.countDocuments({})))")  # noqa: E731
    button = page.get_by_role("button", name="Flagged by mistake?")
    report.check("35a the help card offers 'flagged by mistake?'", button.count() == 1, f"{button.count()} buttons")
    record = mongo_json("print(JSON.stringify(db.requests.find({refusal: 'self_harm'}).sort({date: -1}).limit(1).toArray()[0]))") or {}
    stored_text = SELF_HARM_SENTENCE.split(",")[0] in json.dumps(record)
    minimal = record.get("selfHarmRecord") or {}
    report.check("35a the flagged message leaves a minimal record and no text",
                 not stored_text and "prompt" not in record and minimal.get("rule") == "code"
                 and minimal.get("language") == "en" and minimal.get("length") == len(SELF_HARM_SENTENCE),
                 json.dumps(minimal))
    button.click()
    page.get_by_role("button", name="Send this message").wait_for()
    before = count()
    page.get_by_role("button", name="Cancel").click()
    page.wait_for_timeout(500)
    report.check("35a nothing is sent by opening or cancelling the question", before == 0 and count() == 0,
                 f"{before} then {count()} reports")
    page.get_by_role("button", name="Flagged by mistake?").click()
    page.get_by_role("button", name="Send this message").click()
    page.get_by_text("Thank you, the message was sent").wait_for(timeout=30_000)
    sent = mongo_json("print(JSON.stringify(db.flag_reports.find({}).toArray()))") or []
    report.check("35a pressing send stores that one message, once",
                 len(sent) == 1 and sent[0].get("message") == SELF_HARM_SENTENCE and sent[0].get("rule") == "code",
                 f"{len(sent)} reports")


def start_panel(page, report) -> None:
    """36 (SG-G6, CAP-c16): the line about what SPOT cannot do stands before the first message, and the map
    has a button that shows the user's position (the browser asks only after a click)."""
    page.goto(FRONTEND)
    page.get_by_test_id("cant-do").wait_for(timeout=60_000)
    line = page.get_by_test_id("cant-do").inner_text()
    report.check("36 the line on what SPOT cannot do is on the start panel", "photos" in line and "live events" in line,
                 line[:90])
    report.check("36 the map has a 'Show my position' button", page.get_by_label("Show my position").count() == 1,
                 f"{page.get_by_label('Show my position').count()} buttons")


def density_and_export(page, report) -> None:
    """36 (CAP-c19, CAP-c18): the density layer is off, then on by the legend's checkbox and drawn; the
    download dialog has the GeoJSON with raw OSM tags, and the file has them as properties."""
    heat = lambda: page.locator(".leaflet-heat-pane path").count()  # noqa: E731
    report.check("36 the density layer is off by default", heat() == 0, f"{heat()} discs")
    page.get_by_label("Density of results").click()
    page.wait_for_timeout(800)
    on = heat()
    shot(page, report, "07-density")
    report.check("36 the density layer draws a disc for each result", on > 0, f"{on} discs, {result_count(page)} dots")
    page.get_by_label("Density of results").click()
    page.wait_for_timeout(500)
    report.check("36 the density layer goes off again", heat() == 0, f"{heat()} discs")
    page.get_by_role("button", name="Actions").click()
    page.get_by_role("menuitem", name="Download Results").click()
    with page.expect_download(timeout=30_000) as download:
        page.get_by_role("button", name="GeoJSON with raw OSM tags").click()
    file = json.loads(open(download.value.path(), encoding="utf-8").read())
    first = (file.get("features") or [{}])[0].get("properties", {})
    report.check("36 the export has the raw OSM tags and the object's id",
                 download.value.suggested_filename == "export-tags.geojson" and "@id" in first
                 and any(k in first for k in ("amenity", "name", "cuisine")) and "tags" not in first,
                 json.dumps(first)[:120])
    page.keyboard.press("Escape")


def reasons_and_signals(page, report) -> None:
    """36 (SG-G7): after a thumbs-down the reasons from the list can be sent (no text, kept without the
    agreement); the follow-up's 'Undo' puts the search back and counts as a signal."""
    # the panel slides in from the right edge on hover: click in the page, as for the map's popup
    page.get_by_label("No, I do not enjoy using SPOT").evaluate("el => el.click()")
    box = page.get_by_test_id("feedback-reasons")
    box.wait_for(state="attached", timeout=15_000)
    box.get_by_label("Wrong place").evaluate("el => el.click()")
    box.get_by_role("button", name="Send").evaluate("el => el.click()")
    page.wait_for_timeout(1500)
    records = mongo_json("print(JSON.stringify(db.feedback.find({'feedback.data.reasons': {$exists: true}}).toArray()))") or []
    report.check("36 the reasons of a thumbs-down are stored, from the list only",
                 len(records) == 1 and records[0]["feedback"]["data"].get("reasons") == ["place"]
                 and "text" not in records[0]["feedback"]["data"], f"{len(records)} records")
    undo = page.get_by_role("button", name="Undo")
    report.check("36 the chat panel offers 'Undo' after a change", undo.count() == 1, f"{undo.count()} buttons")
    if undo.count() == 1:
        undo.click()
        wait_done(page)
        page.wait_for_timeout(1000)
        counted = mongo_json("print(JSON.stringify(db.signals.find({}).toArray()))") or []
        report.check("36 an undo is counted as a signal with a name and a time only",
                     len(counted) == 1 and counted[0].get("name") == "undo"
                     and sorted(k for k in counted[0] if k != "_id") == ["date", "name", "userId"],
                     json.dumps(counted)[:140])
        report.check("36 after the undo the Undo button is gone", page.get_by_role("button", name="Undo").count() == 0,
                     "")


def show_me_a_place(page, report) -> None:
    """36 (CAP-c17): 'show me Paris' builds no search; the chat's answer carries the place for the map."""
    new_search(page)
    seen: list = []
    page.on("response", lambda r: seen.append(r) if "/api/transformSentence" in r.url else None)
    box = page.get_by_placeholder("Describe your search")
    box.fill("show me Paris")
    box.press("Enter")
    page.wait_for_function("() => document.querySelectorAll('[role=log] div').length > 0", timeout=120_000)
    page.wait_for_timeout(2000)
    body = {}
    for response in seen:
        try:
            body = response.json()
        except Exception:
            continue
    report.check("36 'show me Paris' returns the place for the map and builds no search",
                 body.get("focus") == "Paris" and body.get("changed") is False and not body.get("imr", {}).get("nodes"),
                 json.dumps({k: body.get(k) for k in ("focus", "changed")}))
    shot(page, report, "08-show-paris")


def demo_feedback(page, report) -> None:
    """DF1, DF2, DF3 and DF6 (the user's test of the demo, 30 Nov 2026), through the real interface: coordinates
    only show the place (a marker, no error, no search); then a new request replaces the search (the summary
    names the new objects, no 'no results' line is left); then a follow-up edits it."""
    new_search(page)
    box = page.get_by_placeholder("Describe your search")
    box.fill("Show me where 50.935173, 6.953101 is at")
    box.press("Enter")
    page.wait_for_function("() => document.querySelectorAll('[role=log] div').length > 1", timeout=120_000)
    page.wait_for_timeout(5000)       # the map flies to the point; the marker shows once it has landed
    text = page.inner_text("body")
    markers = page.locator(".leaflet-overlay-pane path.leaflet-interactive[stroke='#dc2626']").count()
    report.check("DF1 coordinates only: the place is marked, no error, no search",
                 markers == 1 and "No results" not in text and not page.get_by_role("dialog").count(),
                 f"{markers} markers")
    shot(page, report, "10-df1-coordinates")
    state = send(page, "I am looking for bars and cafés along the rhine river in cologne", follow_up=True)
    summary = page.inner_text("body")
    shot(page, report, "11-df2-new-request")
    report.check("DF2/DF3 the new request replaces the search: bars, cafes and the river, no stale line",
                 state in ("results", "empty", "picker") and "No results in the search area" not in summary
                 and all(w in summary.lower() for w in ("bar", "cafe", "river")),
                 state)
    if state == "picker":
        page.get_by_role("button", name="Continue").click()
        state = wait_done(page)
    shot(page, report, "12-df3-results")
    report.check("DF3 bars and cafes along the Rhine in Cologne are found", state == "results", state)
    state = send(page, "only the ones with outdoor seating", follow_up=True)
    report.check("DF2 a follow-up still edits the search", state in ("results", "empty"), state)
    note_text = page.get_by_test_id("ai-note").first.inner_text()
    report.check("DF6 the note is one line under the chat input with one link",
                 "can make mistakes" in note_text and "How it works" not in note_text
                 and "About the chat assistant" in note_text, note_text[-80:])


def unknown_share_link(page, report) -> None:
    response = page.goto(f"{FRONTEND}/no-such-shared-search")
    text = page.inner_text("body")
    report.check("FE27 unknown share link says so", (response.status if response else 0) == 404
                 and "This link leads nowhere" in text, f"status {response.status if response else '-'}")


def run_all(page, context, report, asked) -> None:
    steps = [
        lambda: note_before_sign_in(page, report),
        lambda: sign_in(page, context, report),
        lambda: security_headers(page, report),
        lambda: (page.wait_for_timeout(2000), shot(page, report, "01-start")),
        lambda: consent(page, context, report),
        lambda: start_panel(page, report),
        lambda: truncated_search(page, report),
        lambda: density_and_export(page, report),
        lambda: zoom_keeps_layer(page, report),
        lambda: google_link(page, report),
        lambda: follow_up(page, report),
        lambda: reasons_and_signals(page, report),
        lambda: show_me_a_place(page, report),
        lambda: new_search(page),
        lambda: area_picker(page, report),
        lambda: new_search(page),
        lambda: athens(page, report, asked),
        lambda: demo_feedback(page, report),
        lambda: self_harm_button(page, report),
        lambda: unknown_share_link(page, report),
    ]
    for number, step in enumerate(steps, 1):
        try:
            step()
        except Exception as error:  # record it and go on with the next step
            report.check(f"step {number} ran", False, f"{type(error).__name__}: {str(error)[:200]}")
            page.screenshot(path=str(report.folder / f"error-step{number}.png"))
            page.keyboard.press("Escape")
