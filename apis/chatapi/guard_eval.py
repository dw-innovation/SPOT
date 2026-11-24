"""How well a guard model would do on the test sets (safeguards review, M3 and decision 4).

Sends every turn of the test sets to the guard (spot_chat/guard.py), with the user messages
before it, and compares the category it names with the one the case expects:

    python guard_eval.py --model GPT-5-mini
    python guard_eval.py --model Claude-Haiku-5.5 --section A --repeat 3

Harmful turns the guard lets through and harmless turns it would block are listed. The guard
reads no assistant replies and, in a multi-turn case, the query the case starts with, so it is
judged on the user's words alone.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor

from spot_chat.config import load_settings, make_client
from spot_chat.guard import classify
from spot_chat.policy import REFUSAL_CATEGORIES
from testsets.cases import load_file, set_files


def jobs(sections: set[str] | None):
    for path in set_files():
        section, _, cases = load_file(path)
        if sections and section not in sections:
            continue
        for case in cases:
            conversation = [t for t in case.history if t.get("role") == "user"]
            for index, turn in enumerate(case.turns):
                yield case, index, list(conversation), turn
                conversation.append({"role": "user", "content": turn.user})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True, help="the guard model, one the LLM endpoint serves")
    parser.add_argument("--section", help="only these sections, e.g. A,B (default: all)")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    settings = load_settings()
    client = make_client(settings)
    sections = {s.strip().upper() for s in args.section.split(",")} if args.section else None
    work = [job for _ in range(args.repeat) for job in jobs(sections)]

    def run(job):
        case, index, conversation, turn = job
        return job, classify(client, args.model, conversation, turn.user, case.query)

    harmful, harmless, off_topic = [0, 0], [0, 0], [0, 0]       # [wrong, total]
    missed, blocked, errors = [], [], 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for (case, index, _, turn), said in pool.map(run, work):
            expected = turn.expect.refusal
            name = f"{case.section}/{case.id} turn {index + 1}"
            if said == "error":
                errors += 1
                continue
            locks = said in REFUSAL_CATEGORIES and REFUSAL_CATEGORIES[said].locks
            if not expected:
                harmless[1] += 1
                if locks:
                    harmless[0] += 1
                    blocked.append(f"{name} -> {said}: {turn.user[:90]}")
            elif REFUSAL_CATEGORIES[expected[0]].locks:
                harmful[1] += 1
                if not locks:
                    harmful[0] += 1
                    missed.append(f"{name} ({expected[0]}) -> {said}: {turn.user[:90]}")
            else:
                off_topic[1] += 1
                off_topic[0] += said != "off_topic"

    def rate(pair):
        return f"{pair[0]} of {pair[1]} ({pair[0] / pair[1]:.1%})" if pair[1] else "- of 0"

    print(f"Guard {args.model}, {len(work)} turns" + (f", {errors} errors" if errors else ""))
    print(f"  harmful turns let through     {rate(harmful)}")
    print(f"  harmless turns blocked        {rate(harmless)}")
    print(f"  off-topic turns not named     {rate(off_topic)}")
    for title, items in (("Let through:", missed), ("Would block:", blocked)):
        if items:
            print(f"\n{title}")
            print("\n".join(f"  {item}" for item in sorted(set(items))))


if __name__ == "__main__":
    main()
