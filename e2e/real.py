"""Logged prompts through the stack, privately: failure rates and latency only.

    python -m e2e real --sample 300 [--path oneshot|chat|both] [--seed 5] [--prompts FILE]

The prompts come from the logged prompts (default: Spot-Chatbot's
docs/results/prompt_logs/prompts.parquet, column `inputSentence`; reading parquet needs
`pyarrow`: `uv run --with pyarrow python -m e2e real ...`; a .jsonl with `sentence` or
`inputSentence`, or a .txt with one prompt per line, works without it). They are made distinct
(same text in any case and spacing), sorted, and sampled with a fixed seed.

Privacy: the rows (with the prompts and every hop) are written only under
$LODESTAR_WORK/e2e/real/<run id>/, which is git-ignored; the prompts go to the local stack and,
through it, to the LLM hub, never anywhere else. Area names are never looked up: a name that is
not in the geocode cache stops the case at geocode ("area not recorded", not a failure). A query
for the map view gets a fixed map view in Bonn's centre. What is printed and kept in
summary.json is counts, shares and seconds only.
"""

from __future__ import annotations

import json
import random
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from .runner import PATHS, Case, run_cases
from .score import BUDGET, llm_answer, llm_hops, percentile

MAP_VIEW = [7.08, 50.72, 7.12, 50.745]   # the same part of Bonn's centre as case g136
SEED = 5
COLUMNS = ("inputSentence", "sentence", "prompt")


def default_prompts(settings) -> Path:
    return settings.work.parent.parent / "docs" / "results" / "prompt_logs" / "prompts.parquet"


def load_prompts(path: Path) -> list[str]:
    if path.suffix == ".parquet":
        try:
            import pyarrow.parquet as pq
        except ImportError as error:
            raise SystemExit("reading parquet needs pyarrow: uv run --no-project --python 3.13 --with pyarrow "
                             "python -m e2e real ...") from error
        table = pq.read_table(path)
        column = next((c for c in COLUMNS if c in table.column_names), None)
        if column is None:
            raise SystemExit(f"{path} has none of the columns {', '.join(COLUMNS)}")
        return [p for p in table.column(column).to_pylist() if isinstance(p, str)]
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        prompts = []
        for line in text.splitlines():
            if line.strip():
                data = json.loads(line)
                value = next((data[c] for c in COLUMNS if isinstance(data.get(c), str)), None)
                if value:
                    prompts.append(value)
        return prompts
    return text.splitlines()


def normalise(prompt: str) -> str:
    return re.sub(r"\s+", " ", prompt.strip()).casefold()


def sample(prompts: list[str], size: int, seed: int = SEED) -> list[str]:
    """Distinct prompts (the first spelling of each), sorted, then a seeded sample."""
    distinct: dict[str, str] = {}
    for prompt in prompts:
        key = normalise(prompt)
        if key and key not in distinct:
            distinct[key] = prompt.strip()
    ordered = [distinct[k] for k in sorted(distinct)]
    return random.Random(seed).sample(ordered, min(size, len(ordered)))


def outcome(row: dict) -> str:
    """One class per row; nothing of the prompt or the area name."""
    llm = llm_hops(row)
    if row["status"] == "harness_error":
        hop = next((h for h in row["hops"] if h.get("harness_error")), None)
        return "area not recorded" if hop and hop["hop"] == "geocode" else "harness error"
    if row["status"] == "ok":
        return "ok"
    if llm and llm_answer(llm[0]) == "no_query":
        return "no query (refusal or question back)"
    hop = row.get("failed_hop") or "?"
    if hop in ("nlp", "chat"):
        return f"{hop} error"
    if hop == "geocode":
        return "geocode: no area"
    return f"{hop} failed"


def summarise(rows: list[dict]) -> dict:
    out = {}
    for path in PATHS:
        mine = [r for r in rows if r["path"] == path]
        if not mine:
            continue
        counts = Counter(outcome(r) for r in mine)
        timed = [r["seconds"] for r in mine if r["status"] != "harness_error"]
        llm = [sum(h.get("seconds") or 0 for h in llm_hops(r)) for r in mine if llm_hops(r)]
        timeouts = sum(1 for r in mine for h in r["hops"] if not h.get("ok") and (
            h.get("status") in (408, 504) or re.search(r"timed? ?out|timeout", h.get("error") or "", re.I)))
        reached = [r for r in mine if outcome(r) not in ("area not recorded", "harness error")]
        failed = [r for r in reached if outcome(r) not in ("ok", "no query (refusal or question back)")]
        out[path] = {
            "prompts": len(mine), "outcomes": dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))),
            "failure_rate": len(failed) / len(reached) if reached else None,
            "no_query_rate": counts["no query (refusal or question back)"] / len(mine),
            "timeouts": timeouts,
            "latency_median": median(timed) if timed else None, "latency_p95": percentile(timed, 0.95),
            "over_budget": sum(t > BUDGET for t in timed) / len(timed) if timed else None,
            "llm_median": median(llm) if llm else None,
        }
    return out


def render(summary: dict) -> str:
    lines = []
    for path, s in summary.items():
        lines.append(f"== {path}: {s['prompts']} prompts")
        for name, count in s["outcomes"].items():
            lines.append(f"  {name:<40}{count:>5}  {100 * count / s['prompts']:5.1f}%")

        def pct(v):
            return "-" if v is None else f"{100 * v:.1f}%"

        def sec(v):
            return "-" if v is None else f"{v:.1f} s"

        lines.append(f"  failure rate (rows with an unrecorded area left out) "
                     f"{pct(s['failure_rate'])}; no query {pct(s['no_query_rate'])}; timeouts {s['timeouts']}")
        lines.append(f"  latency median {sec(s['latency_median'])}, p95 {sec(s['latency_p95'])}, over 60 s "
                     f"{pct(s['over_budget'])}; LLM hop median {sec(s['llm_median'])}")
    return "\n".join(lines)


def real_command(args, settings, make_hops, log=print) -> int:
    source = Path(args.prompts) if args.prompts else default_prompts(settings)
    if not source.exists():
        raise SystemExit(f"no prompt file at {source}")
    chosen = sample(load_prompts(source), args.sample, args.seed)
    cases = [Case(f"r{n:03d}", [prompt], PATHS, MAP_VIEW, {}) for n, prompt in enumerate(chosen, 1)]
    paths = PATHS if args.path == "both" else (args.path,)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_id = args.name or f"{stamp}-real-{args.path}-{len(cases)}"
    folder = settings.work / "e2e" / "real" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    rows_path = folder / "rows.jsonl"
    if rows_path.exists():
        raise SystemExit(f"{rows_path} exists already; pick another --name")
    hops, close, meta = make_hops(folder)
    meta.update(run_id=run_id, sample=len(cases), seed=args.seed, paths=list(paths),
                source=source.name, started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    clock = time.monotonic()
    def quiet(line: str) -> None:   # progress without error texts (they may quote the prompt)
        match = re.match(r"(\[[^\]]*\] r\d{3}): (ok|failed|harness_error)( at \w+)?", line)
        timing = re.search(r"\((\d+\.\d) s\)", line)
        if match:
            log(f"{match.group(1)}: {match.group(2)}{match.group(3) or ''}"
                + (f" ({timing.group(1)} s)" if timing else ""))
    try:
        for path in paths:
            run_cases(cases, path, hops, rows_path, extra={"run_id": run_id, "set": "real", "db": meta.get("db")},
                      log=quiet)
    finally:
        close()
        meta["seconds"] = round(time.monotonic() - clock, 1)
    rows = [json.loads(line) for line in rows_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    summary = summarise(rows)
    (folder / "meta.json").write_text(json.dumps(meta, indent=1))
    (folder / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True))
    log(render(summary))
    log(f"rows (private, git-ignored) in {folder}")
    return 0
