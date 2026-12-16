"""Weekly numbers from the API log: how many chat turns ended how, and what stands out.

The API writes one line per /chat call with its outcome and no message text:

    2026-11-24 10:15:02,113 INFO spot.api: chat outcome=crime locked=True ...

Pipe the log in and read the table, for example once a week:

    docker logs spot-chat 2>&1 | python log_summary.py
    python log_summary.py api.log --by day

Outcomes: ok, a refusal category (self_harm, violence, targeting_people, crime, hate,
off_topic), and the errors rate_limited, forged_history, switched_off, llm_error, timeout.
A category is flagged when its share in the latest period is at least twice its share in
the periods before, and it happened at least 5 times.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from collections import Counter

LINE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})[ T][\d:.,]+\s+\w+\s+spot\.api: chat outcome=(\S+)")
REFUSALS = ("self_harm", "violence", "targeting_people", "crime", "hate", "off_topic")
ERRORS = ("rate_limited", "forged_history", "switched_off", "llm_error", "timeout")
MIN_COUNT = 5


def period(day: str, by: str) -> str:
    if by == "day":
        return day
    year, week, _ = dt.date.fromisoformat(day).isocalendar()
    return f"{year}-W{week:02d}"


def count(lines, by: str = "week") -> dict[str, Counter]:
    periods: dict[str, Counter] = {}
    for line in lines:
        match = LINE_RE.search(line)
        if match:
            periods.setdefault(period(match.group(1), by), Counter())[match.group(2)] += 1
    return dict(sorted(periods.items()))


def flags(periods: dict[str, Counter]) -> list[str]:
    """Categories whose share jumped in the latest period."""
    if len(periods) < 2:
        return []
    *earlier, (name, latest) = periods.items()
    before = sum((c for _, c in earlier), Counter())
    found = []
    for outcome in REFUSALS + ERRORS:
        now, then = latest[outcome], before[outcome]
        share_now = now / max(1, sum(latest.values()))
        share_then = then / max(1, sum(before.values()))
        if now >= MIN_COUNT and share_now >= 2 * share_then:
            found.append(f"{outcome}: {now} in {name} ({share_now:.1%} of turns, before {share_then:.1%})")
    return found


def report(periods: dict[str, Counter]) -> str:
    if not periods:
        return "No chat lines found."
    columns = ["ok", *REFUSALS, *ERRORS]
    seen = [c for c in columns if any(p[c] for p in periods.values())]
    seen += sorted({o for p in periods.values() for o in p} - set(columns))
    lines = ["period     turns  declined  " + "  ".join(f"{c:>10}" for c in seen)]
    for name, outcomes in periods.items():
        total = sum(outcomes.values())
        declined = sum(outcomes[c] for c in REFUSALS)
        lines.append(f"{name:<10} {total:>5}  {declined / total:>8.1%}  "
                     + "  ".join(f"{outcomes[c]:>10}" for c in seen))
    found = flags(periods)
    lines += ["", "Stands out:" if found else "Nothing stands out."] + [f"  {f}" for f in found]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("log", nargs="?", help="log file (default: standard input)")
    parser.add_argument("--by", choices=("week", "day"), default="week")
    args = parser.parse_args()
    with (open(args.log, encoding="utf-8", errors="replace") if args.log else sys.stdin) as source:
        print(report(count(source, args.by)))


if __name__ == "__main__":
    main()
