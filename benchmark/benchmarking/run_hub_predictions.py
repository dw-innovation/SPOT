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

With `--nlp <kid2-spot-central-nlp-api checkout>` the system prompt is that checkout's
`data/prompt.txt` (unless `--prompt_file` is given) and the user message is built by that checkout's
own `app/hints.py` (`user_message`: the notes some sentences get, `NLP_HINTS` as in the service), so
the benchmark sends exactly what the NLP API of that checkout sends. A checkout without
`app/hints.py` (older than the notes) gets the plain message it always sent.

This measures the model's structured output only. What the user gets (the IMR after the NLP
API's conversion, the tag filters, the query result) is measured by the end-to-end benchmark.
"""

import importlib.util
import json
import os
import socket
import sys
import time
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

DEFAULT_TIMEOUT = 240        # seconds, as the NLP API's client
DEFAULT_MAX_TOKENS = 10000   # as the NLP API's client


def plain_message(sentence: str) -> str:
    """The user message of the NLP API before the notes (and of a checkout without app/hints.py)."""
    return f"SENTENCE: {sentence}\n\nOUTPUT:"


def nlp_user_message(nlp: str | Path):
    """The user-message builder of an NLP checkout: its own `app/hints.py` `user_message`, loaded from
    that file (not from whatever is on the path), or the plain message when the checkout has none."""
    path = Path(nlp) / "app" / "hints.py"
    if not path.exists():
        return plain_message
    name = f"_nlp_hints_{abs(hash(str(path.resolve())))}"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module   # a dataclass needs its module registered
        spec.loader.exec_module(module)
    return sys.modules[name].user_message


def nlp_prompt_file(nlp: str | Path) -> Path:
    return Path(nlp) / "data" / "prompt.txt"


def build_messages(system_prompt: str, sentence: str, lowercase: bool = False, user_message=None) -> list:
    """The chat messages the NLP API sends for one sentence (as written since NLP14; it used to
    lowercase it). `user_message` is the NLP checkout's builder (`nlp_user_message`); without one
    the plain message."""
    text = sentence.lower() if lowercase else sentence
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": (user_message or plain_message)(text)},
    ]


def build_body(model: str, system_prompt: str, sentence: str, max_tokens: int = DEFAULT_MAX_TOKENS,
               cache: bool = False, lowercase: bool = False, user_message=None) -> dict:
    body = {
        "model": model,
        "messages": build_messages(system_prompt, sentence, lowercase=lowercase, user_message=user_message),
        "temperature": 0,
        "max_tokens": max_tokens,
    }
    if not cache:
        body["cache"] = {"no-cache": True}
    return body


def predict(sentence: str, *, post, endpoint: str, key: str, model: str, system_prompt: str,
            max_tokens: int = DEFAULT_MAX_TOKENS, cache: bool = False, timeout: float = DEFAULT_TIMEOUT,
            retries: int = 2, pause: float = 5.0, lowercase: bool = False, user_message=None) -> dict:
    """Ask the hub for one sentence. `post` is `requests.post` (or a stand-in in tests).
    A failure after the retries gives an empty `model_result` and the error, so the scorer
    counts the row as wrong instead of the run stopping."""
    url = endpoint.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    body = build_body(model, system_prompt, sentence, max_tokens=max_tokens, cache=cache, lowercase=lowercase,
                      user_message=user_message)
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
    parser.add_argument("--prompt_file",
                        help="the NLP API's system prompt (default with --nlp: its data/prompt.txt)")
    parser.add_argument("--nlp", help="a kid2-spot-central-nlp-api checkout: its prompt and its user message "
                                      "(app/hints.py), as that NLP API sends them")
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
    if not args.prompt_file and not args.nlp:
        missing.append("--prompt_file or --nlp")
    if missing:
        parser.error("not set: " + ", ".join(missing))
    if args.ipv4:
        prefer_ipv4()

    system_prompt = Path(args.prompt_file or nlp_prompt_file(args.nlp)).read_text(encoding="utf-8")
    user_message = nlp_user_message(args.nlp) if args.nlp else None
    gold = pd.read_excel(args.gold_file_path, sheet_name=args.gold_sheet_name)
    sentences = [str(s) for s in gold["sentence"].tolist()]
    if args.limit:
        sentences = sentences[:args.limit]

    started = time.monotonic()
    rows = run(sentences, workers=args.workers, post=requests.post, endpoint=args.endpoint, key=key,
               model=args.model, system_prompt=system_prompt, max_tokens=args.max_tokens,
               cache=args.cache, timeout=args.timeout, retries=args.retries, lowercase=args.lowercase,
               user_message=user_message)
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
