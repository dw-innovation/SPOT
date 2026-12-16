"""Free-mode conversations for persona testing.

One turn per call, so an agent playing a user can read the answer and write the next message. No expectation is
checked: every turn is saved (reply, final query, tools, summary box, result count, the hop that failed, if any).

    python -m e2e persona say --dir <conversation folder> --text "<the user's message>"
    python -m e2e persona show --dir <conversation folder>
    python -m e2e persona replay --dir <folder> --into <new folder> --turn N   # the same user messages again

The folder holds state.json (what the frontend holds between turns: the chat's query, the history, the placed
search query, the last search result) and turns.jsonl (one record per turn). It is the suite's own `play_turn`
with an empty expectation, so the frontend's state is the real one (the Node bridge), the search runs on the query
API. A harness problem (the hub, an unrecorded area) is written as a record with `harness: true`; it is not a
finding."""

from __future__ import annotations

import json
from pathlib import Path


def add_arguments(sub) -> None:
    cmd = sub.add_parser("persona", help="one free-mode chat turn per call, state kept in a folder (persona testing)")
    cmd.add_argument("action", choices=["say", "show", "replay"])
    cmd.add_argument("--dir", required=True, help="the conversation's folder (created)")
    cmd.add_argument("--text", help="say: the user's message")
    cmd.add_argument("--into", help="replay: a new folder; the user's messages of --dir up to --turn are sent again")
    cmd.add_argument("--turn", type=int, help="replay: the last turn to send again (0-based)")


def load_state(folder: Path):
    from .conversations import State
    path = folder / "state.json"
    if not path.exists():
        return State()
    return State(**json.loads(path.read_text(encoding="utf-8")))


def save_state(folder: Path, state) -> None:
    from dataclasses import asdict
    (folder / "state.json").write_text(json.dumps(asdict(state), ensure_ascii=False), encoding="utf-8")


def brief(record: dict) -> dict:
    """What a persona sees and the log keeps, without the bulky tool-call arguments."""
    keep = ("turn", "user", "status", "hop", "error", "reply", "query", "changed", "tools", "refusal", "limitations",
            "focus", "count", "summary", "chat_seconds", "harness")
    return {key: record.get(key) for key in keep if key in record}


def play_one(settings, folder: Path, text: str) -> dict:
    from .conversations import (Check, ConvCase, ConvTurn, DEFAULT_BBOX, SuiteHops, chat_modules, play_turn)
    from .frontend import BridgeError, FrontendBridge
    from .geocode import GeocodeCache, GeocodeCacheMiss
    from .runner import Case as HopCase
    from .runner import HarnessError, Trace, new_request_id
    folder.mkdir(parents=True, exist_ok=True)
    chat = chat_modules(settings)
    descriptors = chat.descriptors.get_descriptors()
    state = load_state(folder)
    turns_file = folder / "turns.jsonl"
    index = sum(1 for _ in turns_file.open(encoding="utf-8")) if turns_file.exists() else 0
    turn = ConvTurn(text, chat.cases.parse_expect({}), Check())
    case = ConvCase(f"persona-{folder.name}", "persona", [turn])
    trace = Trace(new_request_id())
    hop_case = HopCase(case.id, [text], ("chat",), list(DEFAULT_BBOX))
    bridge = FrontendBridge(settings, log_file=folder / "node.log")
    bridge.start()
    try:
        hops = SuiteHops(settings, bridge, GeocodeCache(settings.geocode_dir))
        try:
            record = play_turn(case, turn, index, hops, trace, hop_case, state, chat, descriptors, None, 4.0)
        except (HarnessError, GeocodeCacheMiss, BridgeError) as error:
            record = {"turn": index, "user": text, "status": "harness_error", "harness": True,
                      "error": f"{type(error).__name__}: {error}"}
    finally:
        bridge.close()
    if not record.get("harness"):
        save_state(folder, state)
    with turns_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(brief(record), ensure_ascii=False) + "\n")
    return brief(record)


def command(args, settings, stack_env, commits) -> int:
    folder = Path(args.dir)
    if args.action == "show":
        path = folder / "turns.jsonl"
        print(path.read_text(encoding="utf-8") if path.exists() else "")
        return 0
    if args.action == "replay":
        if not (args.into and args.turn is not None):
            raise SystemExit("replay needs --into and --turn")
        users = [json.loads(line)["user"] for line in (folder / "turns.jsonl").read_text(encoding="utf-8").splitlines()
                 if line.strip() and not json.loads(line).get("harness")]
        last = None
        for message in users[: args.turn + 1]:
            last = play_one(settings, Path(args.into), message)
        print(json.dumps(last, ensure_ascii=False, indent=1))
        return 0
    if not args.text:
        raise SystemExit("say needs --text")
    print(json.dumps(play_one(settings, folder, args.text), ensure_ascii=False, indent=1))
    return 0
