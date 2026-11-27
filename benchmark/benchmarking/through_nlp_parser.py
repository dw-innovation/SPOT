"""Predictions as the central NLP reads them: each `model_result` through the NLP's own
`parse_model_output`, written back as YAML for the scorer (the one-shot path never sees the raw
text). An answer the NLP cannot read keeps its text, so the scorer counts it as unparsable.

    python -m benchmarking.through_nlp_parser <in.jsonl> <out.jsonl> [--nlp <central NLP checkout>]

The NLP checkout defaults to `kid2-spot-central-nlp-api` next to this repository
(`LODESTAR_ROOT`, as the e2e harness finds it).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]


def nlp_checkout() -> Path:
    return Path(os.getenv("LODESTAR_ROOT", REPO.parent)) / "kid2-spot-central-nlp-api"


def convert(src: Path, dst: Path, nlp: Path) -> tuple[int, int]:
    sys.path.insert(0, str(nlp / "app"))
    from yaml_parser import ModelOutputError, parse_model_output  # the NLP's own reader

    rows = bad = 0
    with src.open(encoding="utf-8") as inp, dst.open("w", encoding="utf-8") as out:
        for line in inp:
            row = json.loads(line)
            rows += 1
            try:
                data = parse_model_output(row["model_result"])
                row["model_result"] = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
            except ModelOutputError:
                bad += 1
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    return rows, bad


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("src")
    parser.add_argument("dst")
    parser.add_argument("--nlp", default=str(nlp_checkout()))
    args = parser.parse_args()
    rows, bad = convert(Path(args.src), Path(args.dst), Path(args.nlp))
    print(f"{args.src}: {rows} rows, {bad} unreadable by the NLP parser")


if __name__ == "__main__":
    main()
