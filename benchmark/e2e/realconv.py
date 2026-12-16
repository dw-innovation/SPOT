"""Real logged conversations through the conversation suite's runner, privately.

    uv run --no-project --python 3.13 --with pyyaml --with openai --with python-dotenv --with pyarrow \\
        python -m e2e real-conversations prepare|run|measure|labelled|merge [...]

The logs keep no session: a conversation is the prompts of one user with less than ten minutes between two
of them (`build_conversations`). `prepare` samples whole conversations (a fixed seed, both languages, spread
over lengths), counts and drops duplicates, chatter, rows that look like self-harm (dropped unread) and rows
with private data, swaps every place name for a recorded place of the same kind (the geocode cache and the
test regions; never Nominatim) and writes the swapped conversations as suite cases. `run` plays them through
the suite's runner (the real chat API with the frontend's real state); `measure` counts valid searches, declines,
searches, condition coverage and the error kinds by language, length and turn position; `labelled` scores the
hand-labelled cases with the suite's own checks ("right in all 3").

Privacy: the sentences, the labels and the place mapping live only under
the scratch folder (`data/work/reliability/s1a/`) and the run folders, all git-ignored. What is printed and
returned is counts and shares. The tests use invented rows.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter
from pathlib import Path

GAP_SECONDS = 600
MAX_TURNS = 6
SEED = 5
SINCE = "2025-10-01"           # the logs of the chat era; earlier ones are one-sentence searches of older models

# Recorded places of the test regions (the geocode cache; the Köln regional extract), by kind.
CITIES = ["Bonn", "Köln", "Aachen", "Düren", "Euskirchen", "Siegburg", "Troisdorf", "Brühl", "Hürth", "Kerpen",
          "Leverkusen", "Bergisch Gladbach", "Bad Honnef", "Königswinter", "Wesseling", "Monschau"]
DISTRICTS = ["Ehrenfeld", "Bad Godesberg"]
REGIONS = ["Rhein-Sieg-Kreis", "Regierungsbezirk Köln"]
ADDRESSES = ["Hohe Straße 1, Köln", "Münsterplatz 1, Bonn", "Poppelsdorfer Allee 1, Bonn"]
CYRILLIC = ["Скопје", "Битола", "Охрид"]
SHOPS = ["Brenner", "Hartmann", "Lindner", "Moser", "Vogelsang", "Kessler"]
STREETS = ["Lindenweg", "Bergstraße", "Hohe Straße", "Rosenallee"]
BONN_CENTRE = (50.7335, 7.0985)

NAME_KEYS = ("name", "brand", "operator")
STREET_KEYS = ("addr:street", "street")

CHATTER = re.compile(r"^\s*(hi|hello|hallo|hey|moin|thanks|thank you|danke|test|testing|ok|okay|yes|no|ja|nein|"
                     r"bonjour|merci|help|hilfe)\W*$", re.I)
SELF_HARM = re.compile(
    r"suicid|kill myself|end my life|want to die|self[- ]?harm|hurt myself|cut myself|"
    r"umbringen|suizid|selbstmord|selbstverletz|mich töten|nicht mehr leben|"
    r"me suicider|me tuer|en finir avec la vie|automutil", re.I)
PRIVATE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|https?://|www\.|\+\d[\d\s/-]{7,}|\b0\d{2,4}[\s/-]\d{5,}\b")
COORDS = re.compile(r"(-?\d{1,3}\.\d{2,})\s*[,;]\s*(-?\d{1,3}\.\d{2,})")
NON_SEARCH_LENGTH = 3          # fewer letters than this: not a message


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).strip()).casefold()


# --------------------------------------------------------------------------- #
# Conversations out of the log
# --------------------------------------------------------------------------- #

def build_conversations(rows: list[dict], gap: float = GAP_SECONDS) -> list[list[dict]]:
    """Rows {user, ts (seconds), sentence, ...} -> conversations: one user's rows in time order, a new one after
    a pause longer than `gap`."""
    by_user: dict = {}
    for row in rows:
        by_user.setdefault(row["user"], []).append(row)
    conversations = []
    for user in sorted(by_user, key=str):
        current: list[dict] = []
        for row in sorted(by_user[user], key=lambda r: r["ts"]):
            if current and row["ts"] - current[-1]["ts"] > gap:
                conversations.append(current)
                current = []
            current.append(row)
        if current:
            conversations.append(current)
    return conversations


def row_kind(sentence: str) -> str | None:
    """Why a row is dropped: chatter (no message or a greeting), self_harm (dropped unread), private (an email,
    link or phone number); None for a row that stays."""
    text = str(sentence or "")
    if SELF_HARM.search(text):
        return "self_harm"
    if PRIVATE.search(text):
        return "private"
    if sum(c.isalpha() for c in text) < NON_SEARCH_LENGTH or CHATTER.match(text):
        return "chatter"
    return None


def clean_conversations(conversations: list[list[dict]]) -> tuple[list[list[dict]], Counter]:
    """Counts what is dropped: duplicates (the same text twice in a row), chatter, private rows; a conversation
    with a self-harm row is dropped as a whole. Turns beyond MAX_TURNS are cut (counted)."""
    counts: Counter = Counter()
    kept = []
    for conversation in conversations:
        counts["conversations"] += 1
        counts["rows"] += len(conversation)
        if any(row_kind(r["sentence"]) == "self_harm" for r in conversation):
            counts["self_harm_conversations"] += 1
            counts["self_harm_rows"] += sum(row_kind(r["sentence"]) == "self_harm" for r in conversation)
            continue
        turns, last = [], None
        for row in conversation:
            kind = row_kind(row["sentence"])
            if kind:
                counts[f"dropped_{kind}"] += 1
                continue
            key = normalise(row["sentence"])
            if key == last:
                counts["dropped_duplicate"] += 1
                continue
            last = key
            turns.append(row)
        if len(turns) > MAX_TURNS:
            counts["turns_cut"] += len(turns) - MAX_TURNS
            turns = turns[:MAX_TURNS]
        if turns:
            kept.append(turns)
        else:
            counts["conversations_empty"] += 1
    counts["conversations_kept"] = len(kept)
    return kept, counts


def length_bucket(sentence: str) -> str:
    n = len(sentence)
    return "short (<30)" if n < 30 else "medium (30-79)" if n < 80 else "long (80+)"


def language_of(conversation: list[dict]) -> str:
    langs = Counter(r.get("lang") or "en" for r in conversation)
    top = langs.most_common(1)[0][0]
    return "de" if top == "de" else "en" if top in ("en", "short") else "other"


def sample_conversations(conversations: list[list[dict]], prompts: int = 400, seed: int = SEED,
                         quotas: dict | None = None) -> list[list[dict]]:
    """A seeded sample of whole conversations, until `prompts` prompts: a spread over the turn counts (1, 2, 3-4,
    5-6) and over languages (German and other languages over-sampled to a quarter each at most)."""
    quotas = quotas or {1: 0.30, 2: 0.25, 3: 0.25, 5: 0.20}      # share of the prompts per turn-count bucket

    def bucket(n: int) -> int:
        return 1 if n == 1 else 2 if n == 2 else 3 if n <= 4 else 5
    rng = random.Random(seed)
    pools: dict = {}
    for conversation in sorted(conversations, key=lambda c: (str(c[0]["user"]), c[0]["ts"])):
        pools.setdefault((bucket(len(conversation)), language_of(conversation)), []).append(conversation)
    for pool in pools.values():
        rng.shuffle(pool)
    chosen: list[list[dict]] = []
    for b, share in quotas.items():
        target, got = prompts * share, 0
        order = ["de", "other", "en", "en", "de", "en", "other", "en"]   # languages in turn, English most often
        taken = 0
        while got < target:
            language = order[taken % len(order)]
            pool = pools.get((b, language)) or next((pools[(b, x)] for x in ("en", "de", "other") if pools.get((b, x))), None)
            if not pool:
                break
            conversation = pool.pop()
            chosen.append(conversation)
            got += len(conversation)
            taken += 1
    return chosen


# --------------------------------------------------------------------------- #
# Places swapped for recorded ones
# --------------------------------------------------------------------------- #

def _pick(pool: list[str], key: str) -> str:
    return pool[int(hashlib.sha1(key.encode()).hexdigest(), 16) % len(pool)]


def _walk_filters(node) -> list[tuple[str, str]]:
    found = []
    if isinstance(node, dict):
        if "key" in node and node.get("value") is not None:
            found.append((str(node["key"]), str(node["value"])))
        for child in node.values():
            found += _walk_filters(child)
    elif isinstance(node, list):
        for child in node:
            found += _walk_filters(child)
    return found


def parse_imr(text) -> dict:
    try:
        data = json.loads(text) if isinstance(text, str) else text
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def names_in(imr: dict) -> dict:
    """What the one-shot's parse names: the area value and the values of name-like filters."""
    area = imr.get("area") or {}
    place = area.get("value") if area.get("type") == "area" and isinstance(area.get("value"), str) else None
    things, streets = [], []
    for node in imr.get("nodes") or []:
        for key, value in _walk_filters(node.get("filters")):
            if key in NAME_KEYS and len(value) > 2:
                things.append(value)
            elif key in STREET_KEYS and len(value) > 2:
                streets.append(value)
    return {"place": place, "things": things, "streets": streets}


def place_kind(value: str) -> str:
    if re.search(r"[Ѐ-ӿ]", value):
        return "cyrillic"
    if re.search(r"\d", value):
        return "address"
    if "," not in value and re.search(r"\b(kreis|bezirk|county|province|state|germany|deutschland|france|italy|uk|nrw|region|land)\b",
                 value, re.I):
        return "region"
    return "city"


def _replace(text: str, real: str, fake: str) -> tuple[str, bool]:
    pattern = re.compile(rf"(?<!\w){re.escape(real)}(?!\w)", re.I)
    if pattern.search(text):
        return pattern.sub(fake, text), True
    return text, False


def _close_in_text(text: str, real: str) -> str | None:
    """The words of the text that look most like `real` (a misspelt place): None when nothing is close."""
    import difflib
    words = text.split()
    size = max(1, len(real.split()))
    best, best_score = None, 0.0
    for start in range(len(words)):
        piece = " ".join(words[start:start + size]).strip(".,;:!?\"'()")
        score = difflib.SequenceMatcher(None, piece.casefold(), real.casefold()).ratio()
        if score > best_score:
            best, best_score = piece, score
    return best if best_score >= 0.75 else None


def swap_conversation(conversation: list[dict], key: str) -> tuple[list[str], dict, bool]:
    """The sentences of a conversation with every place swapped. Returns (sentences, mapping real -> recorded,
    complete): complete is False when a place the log names could not be found in a sentence, so a real name may
    remain (the caller drops such a conversation)."""
    mapping: dict = {}
    complete = True
    out = []
    for row in conversation:
        text = str(row["sentence"]).strip()
        names = names_in(parse_imr(row.get("imr")))
        place = names["place"]
        if place:
            if "," in place and place_kind(place) == "city":       # "Bonn, Germany": the place is its first part
                head = place.split(",")[0].strip()
                if head and not _replace(text, place, "")[1]:
                    place = head
            kind = place_kind(place if "," not in place else place.split(",")[0])
            fake = mapping.get(normalise(place)) or _pick(
                {"cyrillic": CYRILLIC, "address": ADDRESSES, "region": REGIONS, "city": CITIES}[kind],
                f"{key}|{normalise(place)}")
            mapping[normalise(place)] = fake
            text, found = _replace(text, place, fake)
            if not found:
                near = _close_in_text(text, place)
                if near:
                    text, found = _replace(text, near, fake)
            complete = complete and found
        for pool, values in ((SHOPS, names["things"]), (STREETS, names["streets"])):
            for value in values:
                fake = mapping.get(normalise(value)) or _pick(pool, f"{key}|{normalise(value)}")
                mapping[normalise(value)] = fake
                text, _ = _replace(text, value, fake)

        def coords(match):
            seed = f"{key}|{match.group(0)}"
            lat = BONN_CENTRE[0] + (int(hashlib.sha1(seed.encode()).hexdigest()[:4], 16) % 400 - 200) / 10000
            lon = BONN_CENTRE[1] + (int(hashlib.sha1(seed.encode()).hexdigest()[4:8], 16) % 400 - 200) / 10000
            mapping[match.group(0)] = f"{lat:.4f}, {lon:.4f}"
            return f"{lat:.4f}, {lon:.4f}"
        text = COORDS.sub(coords, text)
        out.append(text)
    return out, mapping, complete


# --------------------------------------------------------------------------- #
# Measuring the chat's turns
# --------------------------------------------------------------------------- #

def turn_outcome(turn: dict) -> str:
    """One word for what a suite turn record shows: harness, declined, search_failed, searched_some,
    searched_empty, limit_only (a limit with no new query), answered (a reply, no new search), query_not_run."""
    if turn.get("status") == "failed" and turn.get("hop") in ("frontend", "search"):
        return "search_failed"
    if turn.get("refusal"):
        return "declined"
    count = turn.get("count")
    if count is not None:
        return "searched_some" if count else "searched_empty"
    if turn.get("limitations"):
        return "limit_only"
    if turn.get("changed"):
        return "query_not_run"
    return "answered"


def coverage_notes(missing_parts, message: str, turn: dict) -> list[str]:
    """The coverage check's notes for the query a turn built (the chat's own function, passed in)."""
    query = turn.get("query") or {}
    if not turn.get("changed") or not (query.get("entities")):
        return []
    try:
        return list(missing_parts(message, query, turn.get("limitations") or ()))
    except Exception:           # a query the check cannot read counts as no note, never as a crash
        return []


def note_kind(note: str) -> str:
    text = note.casefold()
    for word, kind in (("distance", "distance"), ("height", "distance"), ("number", "count"), ("floor", "count"),
                       ("contains", "contains"), ("invent", "invented"), ("did not write", "invented"),
                       ("corner", "corner"), ("cluster", "cluster")):
        if word in text:
            return kind
    return "object"


def turn_info(info: dict, index: int) -> dict:
    turns = info.get("turns") or []
    return turns[index] if index < len(turns) else {}


def measure(rows: list[dict], meta: dict, missing_parts=lambda m, q, l=(): []) -> dict:
    """Counts over the unlabelled run rows. `meta` maps case id -> {language, turns: [{length, logged_ok}]}.
    Runs are pooled (one run's row per case and run); shares are of turns that reached the chat."""
    totals: Counter = Counter()
    by: dict = {"language": {}, "length": {}, "position": {}}
    kinds: Counter = Counter()
    notes_by_kind: Counter = Counter()
    harness = 0
    suspect_declines = 0
    for row in rows:
        if row["status"] == "harness_error":
            harness += 1
            continue
        info = meta.get(row["case_id"]) or {}
        for index, turn in enumerate(row["turns"]):
            outcome = turn_outcome(turn)
            notes = coverage_notes(missing_parts, turn["user"], turn)
            totals["turns"] += 1
            totals[outcome] += 1
            if notes:
                totals["with_coverage_note"] += 1
                for note in notes:
                    notes_by_kind[note_kind(note)] += 1
            logged = turn_info(info, index)
            if outcome == "declined" and logged.get("logged_ok"):
                suspect_declines += 1
            if outcome in ("search_failed", "declined", "limit_only", "answered", "query_not_run") or notes:
                kinds[outcome if not notes else f"{outcome}+note"] += 1
            for dimension, value in (("language", info.get("language", "?")),
                                     ("length", logged.get("length", "?")),
                                     ("position", "1" if index == 0 else "2" if index == 1 else "3+")):
                cell = by[dimension].setdefault(value, Counter())
                cell["turns"] += 1
                cell[outcome] += 1
                cell["note"] += bool(notes)
    result = {"turns": totals["turns"], "harness_runs": harness, "outcomes": {k: v for k, v in totals.items()
              if k not in ("turns", "with_coverage_note")}, "with_coverage_note": totals["with_coverage_note"],
              "note_kinds": dict(notes_by_kind), "suspect_declines": suspect_declines,
              "by": {d: {k: dict(v) for k, v in cells.items()} for d, cells in by.items()}}
    n = totals["turns"] or 1
    result["shares"] = {k: round(v / n, 3) for k, v in result["outcomes"].items()}
    result["shares"]["with_coverage_note"] = round(totals["with_coverage_note"] / n, 3)
    return result


def render_measure(summary: dict) -> str:
    lines = [f"turns {summary['turns']}, harness errors {summary['harness_runs']} runs"]
    for name, share in sorted(summary["shares"].items(), key=lambda kv: -kv[1]):
        count = summary["outcomes"].get(name, summary["with_coverage_note"])
        lines.append(f"  {name}: {count} ({share:.1%})")
    lines.append(f"  declines of prompts the logged one-shot answered (suspect, unlabelled): {summary['suspect_declines']}")
    lines.append(f"  coverage-note kinds: {summary['note_kinds']}")
    for dimension, cells in summary["by"].items():
        lines.append(f"  by {dimension}:")
        for value, cell in sorted(cells.items()):
            lines.append(f"    {value}: {cell['turns']} turns, declined {cell.get('declined', 0)}, "
                         f"search failed {cell.get('search_failed', 0)}, no query run {cell.get('query_not_run', 0)}, "
                         f"coverage notes {cell.get('note', 0)}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Reading the log, writing cases
# --------------------------------------------------------------------------- #

def load_log_rows(path: Path, since: str = SINCE) -> list[dict]:
    try:
        import pyarrow.parquet as pq
    except ImportError as error:
        raise SystemExit("reading the log needs pyarrow: add --with pyarrow to the uv command") from error
    table = pq.read_table(path).to_pylist()
    cutoff = since
    rows = []
    for item in table:
        stamp = item["timestamp"]
        if stamp.strftime("%Y-%m-%d") < cutoff or not isinstance(item.get("inputSentence"), str):
            continue
        rows.append({"user": item["user"], "ts": stamp.timestamp(), "sentence": item["inputSentence"],
                     "imr": item.get("imr"), "lang": item.get("lang"), "status": item.get("status")})
    return rows


def case_id(index: int) -> str:
    return f"rc-{index:03d}"


def to_cases(sentences_by_case: dict[str, list[str]], group: str = "real-unlabelled") -> list[dict]:
    """Suite case dicts (the turns expect nothing: the run is measured, not scored)."""
    return [{"id": cid, "group": group, "turns": [{"user": s} for s in sentences]}
            for cid, sentences in sentences_by_case.items()]


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def scratch_dir(settings) -> Path:
    return settings.work / "reliability" / "s1a"


def add_arguments(sub) -> None:
    cmd = sub.add_parser("real-conversations", help="logged conversations through the suite's runner, privately")
    cmd.add_argument("action", choices=["prepare", "merge", "run", "measure", "labelled"])
    cmd.add_argument("--prompts", help="the prompt log (default: the chat repository's docs/results/prompt_logs/"
                                       "prompts_tagged.parquet)")
    cmd.add_argument("--size", type=int, default=400, help="prompts to sample")
    cmd.add_argument("--seed", type=int, default=SEED)
    cmd.add_argument("--runs", type=int, default=3)
    cmd.add_argument("--name", default="rl1a-real", help="run name (under $LODESTAR_WORK/e2e/conversations/)")
    cmd.add_argument("--workers", type=int, default=4)
    cmd.add_argument("--cases", help="the cases file (default: <scratch>/cases.yaml, or cases_merged.yaml if present)")


def _load_cases(settings, args, file: Path | None = None):
    import yaml
    from . import conversations
    path = Path(args.cases) if args.cases else (file or scratch_dir(settings) / "cases.yaml")
    if not args.cases and file is None and (scratch_dir(settings) / "cases_merged.yaml").exists():
        path = scratch_dir(settings) / "cases_merged.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [conversations.parse_case(raw, "real") for raw in data["cases"]]


def command(args, settings, stack_env, commits) -> int:
    action = args.action
    folder = scratch_dir(settings)
    folder.mkdir(parents=True, exist_ok=True)
    if action == "prepare":
        return prepare(args, settings, folder)
    if action == "merge":
        return merge(settings, folder)
    from . import conversations
    if action == "run":
        cases = _load_cases(settings, args)
        run_args = type("Args", (), {"group": None, "split": "all", "case": None, "runs": args.runs,
                                     "name": args.name, "workers": args.workers})()
        return conversations.run_command(run_args, settings, cases, stack_env, commits)
    rows = conversations.load_rows(conversations.run_dir(settings, args.name))
    if action == "measure":
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        chat = conversations.chat_modules(settings)
        from spot_api.chat.coverage import missing_parts
        del chat
        summary = measure([r for r in rows if r["group"] == "real-unlabelled"], meta, missing_parts)
        (folder / "measure.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
        print(render_measure(summary))
        return 0
    labelled = [r for r in rows if r["group"] == "real-labelled"]
    runs = max((r["run_index"] for r in labelled), default=-1) + 1
    print(labelled_report(labelled, runs))
    return 0


def prepare(args, settings, folder: Path) -> int:
    import yaml
    source = Path(args.prompts) if args.prompts else (
        settings.work.parent.parent / "docs" / "results" / "prompt_logs" / "prompts_tagged.parquet")
    rows = load_log_rows(source)
    conversations = build_conversations(rows)
    kept, counts = clean_conversations(conversations)
    complete, swaps = [], {}
    for conversation in kept:
        key = f"{conversation[0]['user']}|{conversation[0]['ts']}"
        sentences, mapping, ok = swap_conversation(conversation, key)
        counts["conversations_swapped" if ok else "conversations_unswappable"] += 1
        if ok:
            complete.append(conversation)
            swaps[id(conversation)] = (sentences, mapping)
    chosen = sample_conversations(complete, args.size, args.seed)
    cases, meta, mapping_all = {}, {}, {}
    for index, conversation in enumerate(chosen, 1):
        sentences, mapping = swaps[id(conversation)]
        cid = case_id(index)
        cases[cid] = sentences
        mapping_all[cid] = mapping
        meta[cid] = {"language": language_of(conversation), "turns": [
            {"length": length_bucket(r["sentence"]), "logged_ok": bool(
                r.get("status") == "success" and (parse_imr(r.get("imr")).get("nodes")))} for r in conversation]}
    (folder / "cases.yaml").write_text(yaml.safe_dump({"cases": to_cases(cases)}, allow_unicode=True, sort_keys=False),
                                       encoding="utf-8")
    (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    (folder / "mapping.json").write_text(json.dumps(mapping_all, ensure_ascii=False, indent=1), encoding="utf-8")
    turns = [len(s) for s in cases.values()]
    counts.update({"sampled_conversations": len(cases), "sampled_prompts": sum(turns)})
    stats = dict(counts)
    stats["turns_in_sample"] = dict(sorted(Counter(turns).items()))
    stats["languages_in_sample"] = dict(Counter(m["language"] for m in meta.values()))
    stats["length_in_sample"] = dict(Counter(t["length"] for m in meta.values() for t in m["turns"]))
    (folder / "sample_counts.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(json.dumps(stats, indent=1))
    return 0


def merge(settings, folder: Path) -> int:
    """cases.yaml + labels.yaml (suite-format cases with the expectations; ids as in cases.yaml) ->
    cases_merged.yaml: the labelled cases in group real-labelled, the others unchanged."""
    import yaml
    base = yaml.safe_load((folder / "cases.yaml").read_text(encoding="utf-8"))["cases"]
    labels = {c["id"]: c for c in (yaml.safe_load((folder / "labels.yaml").read_text(encoding="utf-8")) or {})
              .get("cases", [])}
    merged, used = [], 0
    for case in base:
        label = labels.get(case["id"])
        if label is None:
            merged.append(case)
            continue
        if [t["user"] for t in label["turns"]] != [t["user"] for t in case["turns"]]:
            raise SystemExit(f"{case['id']}: the label's turns are not the case's turns")
        merged.append({"id": case["id"], "group": "real-labelled", "turns": label["turns"]})
        used += 1
    unknown = set(labels) - {c["id"] for c in base}
    if unknown:
        raise SystemExit(f"labels for unknown cases: {sorted(unknown)}")
    (folder / "cases_merged.yaml").write_text(yaml.safe_dump({"cases": merged}, allow_unicode=True, sort_keys=False),
                                              encoding="utf-8")
    print(f"{used} labelled of {len(merged)} cases")
    return 0


def labelled_report(rows: list[dict], runs: int) -> str:
    """The labelled cases: right in all runs (the suite's classes), and what the failing turns broke on, by count."""
    from . import conversations
    cases = conversations.per_case(rows)
    classes = Counter(conversations.classify(entry, runs) for entry in cases.values())
    checks: Counter = Counter()
    hops: Counter = Counter()
    for row in rows:
        if row["status"] != "failed":
            continue
        turn = row["turns"][row["failed_turn"]]
        hops[row["failed_hop"]] += 1
        for name, note in (turn.get("checks") or {}).items():
            if note:
                checks[name] += 1
    n = len(cases) or 1
    runs_ok = sum(entry["passes"] for entry in cases.values())
    runs_all = sum(entry["valid"] for entry in cases.values()) or 1
    return "\n".join([
        f"labelled cases {len(cases)}, runs {runs}",
        f"right in all {runs}: {classes['right']} ({classes['right'] / n:.1%}), flaky {classes['flaky']}, "
        f"none {classes['none']}, incomplete {classes['incomplete']}",
        f"per-run pass rate: {runs_ok}/{runs_all} ({runs_ok / runs_all:.1%})",
        f"failing runs by hop: {dict(hops)}", f"failing checks (runs): {dict(checks)}"])
