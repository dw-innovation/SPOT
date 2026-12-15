"""Ask the hub again for the rows of a predictions file that failed (network, DNS: the hub's address
does not always resolve on every machine), and rewrite the file and its summary; the first version
is kept as `<name>.orig.jsonl`. The other rows stay as they are, so the run keeps its answers.

    LLMHUB_ENDPOINT=... LLMHUB_KEY=... LLMHUB_MODEL=... \\
    python -m benchmarking.reask_failed --prompt_file <prompt.txt> <predictions.jsonl> [--ipv4]
    python -m benchmarking.reask_failed --nlp <central NLP checkout> <predictions.jsonl> [--ipv4]

With `--nlp` the rows are asked with that checkout's prompt and user message, as run_hub_predictions.

Exit 1 when a row still fails.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

import requests

from benchmarking.run_hub_predictions import (nlp_prompt_file, nlp_user_message, predict, prefer_ipv4,
                                              summarize)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("predictions")
    parser.add_argument("--prompt_file")
    parser.add_argument("--nlp", help="a central NLP checkout: its prompt and user message")
    parser.add_argument("--model", default=os.getenv("LLMHUB_MODEL"))
    parser.add_argument("--endpoint", default=os.getenv("LLMHUB_ENDPOINT"))
    parser.add_argument("--ipv4", action="store_true")
    args = parser.parse_args()
    if not args.prompt_file and not args.nlp:
        parser.error("--prompt_file or --nlp is needed")
    if args.ipv4:
        prefer_ipv4()
    path = Path(args.predictions)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    failed = [i for i, row in enumerate(rows) if row.get("error")]
    if not failed:
        print(f"{path}: no failed rows")
        return 0
    shutil.copy(path, path.with_suffix(".orig.jsonl"))
    prompt = Path(args.prompt_file or nlp_prompt_file(args.nlp)).read_text(encoding="utf-8")
    user_message = nlp_user_message(args.nlp) if args.nlp else None
    for i in failed:
        rows[i] = predict(rows[i]["sentence"], post=requests.post, endpoint=args.endpoint,
                          key=os.environ["LLMHUB_KEY"], model=args.model, system_prompt=prompt,
                          retries=3, pause=10, user_message=user_message)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    summary = path.with_suffix(".summary.json")
    seconds = json.loads(summary.read_text()).get("seconds", 0.0) if summary.exists() else 0.0
    summary.write_text(json.dumps(summarize(rows, args.model, seconds), indent=1) + "\n", encoding="utf-8")
    left = sum(1 for row in rows if row.get("error"))
    print(f"{path}: {len(failed)} rows asked again, {left} still failing")
    return 1 if left else 0


if __name__ == "__main__":
    raise SystemExit(main())
