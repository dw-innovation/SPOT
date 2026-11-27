"""
Predictions of the production model for the benchmark.

The central NLP API sends every sentence to the LLM hub (an OpenAI-compatible endpoint) with its
system prompt and turns the YAML answer into the IMR. This runner sends the gold sentences to the
hub exactly as the NLP API does (same system prompt, same user message, the sentence as written,
temperature 0, at most 10,000 tokens; `--lowercase` sends it lowercased, as the NLP API did before
NLP14) and writes the raw answers in the format
`evaluate_results.py` reads: one JSON line per gold row, in gold order,
`{"sentence", "model_result"}`, plus the seconds, the token usage and an error per row.

    LLMHUB_ENDPOINT=... LLMHUB_KEY=... LLMHUB_MODEL=... \\
    python -m benchmarking.run_hub_predictions \\
        --gold_file_path <gold.xlsx> --gold_sheet_name <sheet> \\
        --prompt_file <kid2-spot-central-nlp-api>/data/prompt.txt \\
        --out_file_path benchmarking/results/<name>.jsonl

The environment variables have the NLP API's names; `--model` and `--endpoint` override them.
The hub (a LiteLLM proxy) returns a stored answer for a request it has seen before, so every
request asks for a fresh answer unless `--cache` is given. A summary (calls, tokens, errors,
seconds) is written next to the output as `<name>.summary.json`.

This measures the model's structured output only. What the user gets (the IMR after the NLP
API's conversion, the tag filters, the query result) is measured by the end-to-end benchmark.
"""

import json
import os
import socket
import time
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

DEFAULT_TIMEOUT = 240        # seconds, as the NLP API's client
DEFAULT_MAX_TOKENS = 10000   # as the NLP API's client


def build_messages(system_prompt: str, sentence: str, lowercase: bool = False) -> list:
    """The chat messages the NLP API sends for one sentence (as written since NLP14; it used to
    lowercase it)."""
    text = sentence.lower() if lowercase else sentence
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"SENTENCE: {text}\n\nOUTPUT:"},
    ]


def build_body(model: str, system_prompt: str, sentence: str, max_tokens: int = DEFAULT_MAX_TOKENS,
               cache: bool = False, lowercase: bool = False) -> dict:
    body = {
        "model": model,
        "messages": build_messages(system_prompt, sentence, lowercase=lowercase),
        "temperature": 0,
        "max_tokens": max_tokens,
    }
    if not cache:
        body["cache"] = {"no-cache": True}
    return body


def predict(sentence: str, *, post, endpoint: str, key: str, model: str, system_prompt: str,
            max_tokens: int = DEFAULT_MAX_TOKENS, cache: bool = False, timeout: float = DEFAULT_TIMEOUT,
            retries: int = 2, pause: float = 5.0, lowercase: bool = False) -> dict:
    """Ask the hub for one sentence. `post` is `requests.post` (or a stand-in in tests).
    A failure after the retries gives an empty `model_result` and the error, so the scorer
    counts the row as wrong instead of the run stopping."""
    url = endpoint.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    body = build_body(model, system_prompt, sentence, max_tokens=max_tokens, cache=cache, lowercase=lowercase)
    started = time.monotonic()
    error = None
    for attempt in range(retries + 1):
        try:
            response = post(url, headers=headers, json=body, timeout=(10, timeout))
            if response.status_code != 200:
                raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
            data = response.json()
            content = data["choices"][0]["message"].get("content") or ""
            return {
                "sentence": sentence,
                "model_result": content,
                "seconds": round(time.monotonic() - started, 3),
                "usage": data.get("usage") or {},
                "attempts": attempt + 1,
                "error": None,
            }
        except Exception as exc:  # network, HTTP or an answer without choices
            error = f"{type(exc).__name__}: {exc}"
            if attempt < retries:
                time.sleep(pause)
    return {
        "sentence": sentence,
        "model_result": "",
        "seconds": round(time.monotonic() - started, 3),
        "usage": {},
        "attempts": retries + 1,
        "error": error,
    }


def run(sentences: list, workers: int = 4, **kwargs) -> list:
    """Predictions for all sentences, in the order given."""
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return list(pool.map(lambda s: predict(s, **kwargs), sentences))


def summarize(rows: list, model: str, seconds: float) -> dict:
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    for row in rows:
        for name in usage:
            usage[name] += int((row.get("usage") or {}).get(name) or 0)
    return {
        "model": model,
        "calls": len(rows),
        "errors": sum(1 for row in rows if row.get("error")),
        "empty": sum(1 for row in rows if not row.get("model_result")),
        **usage,
        "seconds": round(seconds, 1),
    }


def prefer_ipv4() -> None:
    """Resolve host names to IPv4 only (for networks where IPv6 connections hang)."""
    import urllib3.util.connection as connection
    connection.allowed_gai_family = lambda: socket.AF_INET


def main(argv=None) -> int:
    parser = ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--gold_file_path", required=True)
    parser.add_argument("--gold_sheet_name", required=True)
    parser.add_argument("--prompt_file", required=True,
                        help="the NLP API's system prompt (data/prompt.txt in kid2-spot-central-nlp-api)")
    parser.add_argument("--out_file_path", required=True)
    parser.add_argument("--model", default=os.getenv("LLMHUB_MODEL"))
    parser.add_argument("--endpoint", default=os.getenv("LLMHUB_ENDPOINT"))
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--limit", type=int, default=None, help="only the first N sentences")
    parser.add_argument("--max_tokens", type=int, default=DEFAULT_MAX_TOKENS)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--cache", action="store_true", help="allow the hub's stored answers")
    parser.add_argument("--ipv4", action="store_true", help="connect over IPv4 only")
    parser.add_argument("--lowercase", action="store_true",
                        help="send the sentence lowercased, as the NLP API did before NLP14")
    args = parser.parse_args(argv)

    key = os.getenv("LLMHUB_KEY")
    missing = [name for name, value in (("--model / LLMHUB_MODEL", args.model),
                                        ("--endpoint / LLMHUB_ENDPOINT", args.endpoint),
                                        ("LLMHUB_KEY", key)) if not value]
    if missing:
        parser.error("not set: " + ", ".join(missing))
    if args.ipv4:
        prefer_ipv4()

    system_prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    gold = pd.read_excel(args.gold_file_path, sheet_name=args.gold_sheet_name)
    sentences = [str(s) for s in gold["sentence"].tolist()]
    if args.limit:
        sentences = sentences[:args.limit]

    started = time.monotonic()
    rows = run(sentences, workers=args.workers, post=requests.post, endpoint=args.endpoint, key=key,
               model=args.model, system_prompt=system_prompt, max_tokens=args.max_tokens,
               cache=args.cache, timeout=args.timeout, retries=args.retries, lowercase=args.lowercase)
    out = Path(args.out_file_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    summary = summarize(rows, args.model, time.monotonic() - started)
    out.with_suffix(".summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
