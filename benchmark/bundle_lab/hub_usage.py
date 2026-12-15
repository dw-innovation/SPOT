"""Run a script of this repository and count the LLM hub's tokens and their cost at list prices.

    python -m bundle_lab.hub_usage --out data/work/session1/usage_run1.json \
        evaluate.py data/goldstandard_testing_dataset.xlsx --no-cache --jsonl ... --out ...

Every chat completion the script makes is counted from the response's `usage` (prompt,
completion, cached prompt tokens), per model. The cost uses public list prices in USD per
million tokens (`PRICES`; the hub's internal prices are not exposed). Nothing in the script is
changed: the OpenAI client's `create` is wrapped for this process only.
"""

from __future__ import annotations

import argparse
import atexit
import json
import runpy
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

# USD per 1M tokens (input, output). gpt-oss-120b: the common hosted list price (e.g. Fireworks,
# Together); the hub runs its own deployment, so the team has to supply the internal price.
PRICES = {
    "gpt-oss-120b": (0.15, 0.60),
    "gpt-5-nano": (0.05, 0.40),     # OpenAI list prices
    "gpt-5-mini": (0.25, 2.00),
}

_lock = threading.Lock()
_usage: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))


def price(model: str) -> tuple[float, float] | None:
    return PRICES.get(model.lower())


def record(model: str, usage) -> None:
    if usage is None:
        return
    details = getattr(usage, "prompt_tokens_details", None)
    cached = getattr(details, "cached_tokens", 0) or 0 if details else 0
    with _lock:
        u = _usage[model]
        u["calls"] += 1
        u["prompt_tokens"] += usage.prompt_tokens or 0
        u["completion_tokens"] += usage.completion_tokens or 0
        u["cached_prompt_tokens"] += cached


def report() -> dict:
    out = {"models": {}, "usd": 0.0, "priced": True}
    for model, u in _usage.items():
        p = price(model)
        usd = (u["prompt_tokens"] * p[0] + u["completion_tokens"] * p[1]) / 1e6 if p else None
        out["models"][model] = {**{k: int(v) for k, v in u.items()}, "usd": round(usd, 4) if p else None}
        if p:
            out["usd"] += usd
        else:
            out["priced"] = False
    out["usd"] = round(out["usd"], 4)
    return out


def install() -> None:
    from openai.resources.chat.completions import Completions

    original = Completions.create

    def create(self, *args, **kwargs):
        response = original(self, *args, **kwargs)
        record(str(kwargs.get("model", "")), getattr(response, "usage", None))
        return response

    Completions.create = create


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, help="usage report (.json)")
    parser.add_argument("script", help="the script, e.g. evaluate.py")
    parser.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    install()
    started = time.time()

    def write():
        data = report() | {"seconds": round(time.time() - started, 1), "script": args.script, "args": args.args}
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(data, indent=1), encoding="utf-8")
        print(f"\nHub usage: {json.dumps(data['models'])}  cost at list prices: ${data['usd']}")

    atexit.register(write)
    script_args = args.args[1:] if args.args[:1] == ["--"] else args.args
    sys.argv = [args.script, *script_args]
    sys.path.insert(0, str(Path(args.script).resolve().parent))
    runpy.run_path(args.script, run_name="__main__")


if __name__ == "__main__":
    main()
