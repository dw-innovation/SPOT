"""How steady the official benchmark's rows are across runs: right in all runs, wrong in all, flaky (RL1).

    python -m benchmarking.stability <chat1_eval.xlsx> <chat2_eval.xlsx> <chat3_eval.xlsx> [...]

Per part (dev, held-out, all): the mean perfect match, and the share of sentences that were a perfect match in every
run ("right in all"), in none, or in some. A user meets one run, not a mean of three: "right in all" is the pass^k of
tau-bench. The rows are matched by sentence; the parts are the report's own (`is_holdout`).
"""

from __future__ import annotations

import argparse
import json

import pandas as pd

from .report import PARTS, is_holdout


def stability(paths: list[str]) -> dict:
    runs = []
    for path in paths:
        frame = pd.read_excel(path, index_col=0)
        runs.append(frame.set_index("sentence")["is_perfect_match"].astype(bool))
    table = pd.concat(runs, axis=1, join="inner")
    table.columns = range(len(runs))
    out = {}
    for part in PARTS:
        keep = table.index.map(is_holdout)
        rows = table if part == "all" else table[keep == (part == "holdout")]
        n = len(rows)
        if n == 0:
            continue
        passes = rows.sum(axis=1)
        out[part] = {"sentences": n, "mean": round(float(rows.mean().mean()) * 100, 1),
                     "right_in_all": int((passes == len(runs)).sum()), "wrong_in_all": int((passes == 0).sum()),
                     "flaky": int(((passes > 0) & (passes < len(runs))).sum()),
                     "right_in_all_pct": round(float((passes == len(runs)).mean()) * 100, 1)}
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("evals", nargs="+")
    print(json.dumps(stability(parser.parse_args().evals), indent=1))


if __name__ == "__main__":
    main()
