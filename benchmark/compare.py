"""Compare the hops of two runs case by case: where do they first differ?

    python -m e2e diff <run A> <run B>

Rows are matched by path, case and run index. Times, timestamps, request ids and the
per-request user name are left out; features are compared as a set. With the hub's cache off
only the LLM hops (nlp, chat) may answer differently between two runs of the same code; every
other hop that got the same input must give the same output. A hop that does not is reported as
"not repeatable", and the exit code is 1. One exception is reported apart: the query API cuts
a set at its row limit without an order, so which rows of a truncated set are kept may change
(the counts and the other sets must still match).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .runner import LLM_HOPS

VOLATILE = {"timestamp", "timing", "seconds", "started_at", "startedAt", "request_id", "username",
            "X-Request-ID", "harness_error"}


def normalise(value: Any) -> Any:
    if isinstance(value, dict):
        out = {k: normalise(v) for k, v in value.items() if k not in VOLATILE}
        if isinstance(out.get("features"), list):
            out["features"] = sorted(out["features"], key=lambda f: json.dumps(f, sort_keys=True))
        if isinstance(out.get("distinct_sets"), list):  # the query API lists its sets in no fixed order
            out["distinct_sets"] = sorted(out["distinct_sets"], key=lambda v: json.dumps(v, sort_keys=True))
        return out
    if isinstance(value, list):
        return [normalise(v) for v in value]
    return value


def read_rows(run: Path) -> dict[tuple, dict]:
    path = run / "rows.jsonl" if run.is_dir() else run
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            rows[(row["path"], row["case_id"], row.get("run_index", 0))] = row
    return rows


def _parts_differ(x: dict, y: dict, parts) -> list[str]:
    return [part for part in parts if normalise(x.get(part)) != normalise(y.get(part))]


def truncated_sets(output) -> list[str]:
    if not isinstance(output, dict):
        return []
    return sorted({name for warning in output.get("warnings") or [] if warning.get("type") == "maxNodesExceeded"
                   for name in warning.get("sets") or []})


def same_but_truncated(x: dict, y: dict) -> bool:
    """Run outputs that differ only in which rows of a truncated set were kept. The query API
    cuts a set at its row limit without an order, so the kept rows may change between runs."""
    cut = truncated_sets(x.get("output"))
    if x["hop"] != "run" or not cut or cut != truncated_sets(y.get("output")):
        return False

    def kept(output):
        rest = {k: v for k, v in output.items() if k != "features"}
        return normalise({**rest, "features": [f for f in output["features"] if f.get("set_name") not in cut]})

    return kept(x["output"]) == kept(y["output"]) and x["status"] == y["status"]


def compare_rows(a: dict, b: dict) -> dict:
    """Hop by hop. An LLM hop may answer differently; any other hop that got the same input
    must give the same status and output, else it is "not repeatable"."""
    llm, broken, truncated, same = [], [], [], 0
    for x, y in zip(a["hops"], b["hops"]):
        if (x["hop"], x["turn"]) != (y["hop"], y["turn"]):
            if not llm:
                broken.append(f"{x['hop']} (turn {x['turn']}): run B took {y['hop']} instead")
            break
        outputs = _parts_differ(x, y, ("status", "ok", "output", "fetches"))
        if not outputs:
            same += 1
            continue
        if x["hop"] in LLM_HOPS:
            keys = sorted(k for k in set(x.get("output") or {}) | set(y.get("output") or {})
                          if isinstance(x.get("output"), dict) and isinstance(y.get("output"), dict)
                          and normalise(x["output"].get(k)) != normalise(y["output"].get(k)))
            llm.append(f"{x['hop']} (turn {x['turn']}: {', '.join(keys) or ', '.join(outputs)})")
        elif not _parts_differ(x, y, ("input",)) and same_but_truncated(x, y):
            truncated.append(f"{x['hop']} (turn {x['turn']}: {', '.join(truncated_sets(x['output']))})")
        elif not _parts_differ(x, y, ("input",)):
            broken.append(f"{x['hop']} (turn {x['turn']}): same input, other {', '.join(outputs)}")
    if len(a["hops"]) != len(b["hops"]) and not llm and not broken:
        broken.append(f"{len(a['hops'])} hops in run A, {len(b['hops'])} in run B")
    return {"same": same, "hops": max(len(a["hops"]), len(b["hops"])), "llm": llm, "broken": broken,
            "truncated": truncated}


def diff_runs(run_a: Path, run_b: Path, log=print) -> int:
    rows_a, rows_b = read_rows(run_a), read_rows(run_b)
    same = llm = cut = other = 0
    for key in sorted(set(rows_a) | set(rows_b)):
        path, case_id, run_index = key
        label = f"{path} {case_id} #{run_index}"
        if key not in rows_a or key not in rows_b:
            log(f"{label}: only in {'B' if key not in rows_a else 'A'}")
            other += 1
            continue
        found = compare_rows(rows_a[key], rows_b[key])
        if found["broken"]:
            other += 1
            log(f"{label}: NOT repeatable at {'; '.join(found['broken'])}")
        elif found["llm"] or found["truncated"]:
            llm += bool(found["llm"])
            cut += bool(found["truncated"])
            parts = []
            if found["llm"]:
                parts.append(f"the LLM answered differently at {'; '.join(found['llm'])}")
            if found["truncated"]:
                parts.append(f"other rows kept in truncated sets at {'; '.join(found['truncated'])}")
            log(f"{label}: {'; '.join(parts)}; {found['same']} of {found['hops']} hops the same")
        else:
            same += 1
            log(f"{label}: same hops ({found['hops']})")
    log(f"{same} cases with the same hops, {llm} where an LLM answer differs, {cut} with other rows kept "
        f"in a truncated set, {other} not repeatable")
    return 0 if other == 0 else 1
