"""Layer 3, the query model: the official benchmark (282 gold sentences → structured query), both
paths, scored by `benchmarking/evaluate_results.py` as before the move.

- chat: the chat API's own `evaluate.py --jsonl` in the chat repository (every sentence as the first
  message of a fresh chat, the stack's tag search on 127.0.0.1:5810), counted by its
  `bundle_lab.hub_usage`;
- one-shot: `benchmarking.run_hub_predictions --nlp <checkout>` with the central NLP's prompt and user
  message (its `app/hints.py`; the NLP checkout next to this one, or the folder `./bench official
  --nlp` names, e.g. an export of `./bench ab-export`) and its production model, the answers read
  through that checkout's own parser (`benchmarking.through_nlp_parser`), as the one-shot path reads them.

Every step writes its file under `<bench run>/official/` and is skipped when that file exists, so an
interrupted run carries on where it stopped.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from .config import REPO, BenchSettings

PATHS = ("chat", "oneshot")
TAG_SEARCH = "http://127.0.0.1:5810/search_osm_tag_v2"


def llm_env(settings: BenchSettings) -> dict:
    """LLM_API_KEY, LLM_BASE_URL and LLM_MODEL from the environment, else from the chat's .env (read only)."""
    env = {}
    dotenv = settings.chatbot / ".env"
    if dotenv.exists():
        for line in dotenv.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
                env[key] = value.strip().strip('"').strip("'")
    env.update({k: os.environ[k] for k in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL") if os.getenv(k)})
    return env


def _run(cmd: list[str], cwd: Path, env: dict, log: Path) -> int:
    with log.open("w", encoding="utf-8") as out:
        return subprocess.run(cmd, cwd=cwd, env={**os.environ, **env}, stdout=out,
                              stderr=subprocess.STDOUT).returncode


def predict_chat(settings: BenchSettings, folder: Path, index: int) -> Path:
    out = folder / f"chat{index}.jsonl"
    if out.exists():
        return out
    tmp = out.with_suffix(".partial.jsonl")
    cmd = ["uv", "run", "--no-project", "--python", "3.13", "--with-requirements", "requirements.txt",
           "--with-requirements", "requirements-api.txt", "python", "-m", "bundle_lab.hub_usage",
           "--out", str(folder / f"usage_chat{index}.json"), "evaluate.py", str(settings.gold),
           "--sheet", settings.gold_sheet, "--no-cache", "--workers", str(settings.workers),
           "--jsonl", str(tmp), "--out", str(folder / f"chat{index}_chat.xlsx")]
    log = folder / f"chat{index}.log"
    # `bundle_lab.hub_usage` is this repository's (the chat's own copy moved out in the review split)
    env = {**chat_env(), "PYTHONPATH": os.pathsep.join(filter(None, [str(REPO), os.environ.get("PYTHONPATH")]))}
    code = _run(cmd, settings.chatbot, env, log)
    if code != 0 or not tmp.exists():
        raise RuntimeError(f"the chat's evaluate.py failed (exit {code}), see {log}")
    if TAG_SEARCH_DOWN in log.read_text(encoding="utf-8", errors="replace"):
        # M8 review: since the tag search needs the service token (session 19) the chat ran on its
        # local descriptor check only, and the run still counted (s24 to s27): such a run is no measure.
        raise RuntimeError(f"the chat ran without the stack's tag search ({TAG_SEARCH_DOWN!r} in {log}); "
                           "is the stack up with the service secret?")
    tmp.rename(out)
    return out


# What the chat writes when it cannot ask the tag search and falls back to its local table.
TAG_SEARCH_DOWN = "Tag search unavailable"


def chat_env() -> dict:
    """The chat's evaluate.py: the stack's tag search and the secret its token is signed with (the
    tag search refuses an unsigned call since session 19; without it the chat fell back silently)."""
    from e2e import net
    return {"SPOT_TAG_SEARCH_URL": TAG_SEARCH, "SERVICE_TOKEN_SECRET": net.service_secret(),
            "PYTHONDONTWRITEBYTECODE": "1"}


def predict_oneshot(settings: BenchSettings, folder: Path, index: int, nlp: Path | None = None) -> Path:
    out = folder / f"oneshot{index}.jsonl"
    if out.exists():
        return out
    nlp = Path(nlp or settings.nlp_dir)
    raw = folder / f"oneshot{index}.raw.jsonl"
    llm = llm_env(settings)
    if not raw.exists():
        env = {"LLMHUB_ENDPOINT": llm.get("LLM_BASE_URL", ""), "LLMHUB_KEY": llm.get("LLM_API_KEY", ""),
               "LLMHUB_MODEL": settings.oneshot_model, "PYTHONDONTWRITEBYTECODE": "1"}
        tmp = folder / f"oneshot{index}.raw.partial.jsonl"
        cmd = settings.scorer + ["-m", "benchmarking.run_hub_predictions", "--gold_file_path", str(settings.gold),
                                 "--gold_sheet_name", settings.gold_sheet, "--nlp", str(nlp),
                                 "--out_file_path", str(tmp), "--workers", str(settings.workers), "--ipv4"]
        code = _run(cmd, REPO, env, folder / f"oneshot{index}.log")
        for attempt in range(2):   # rows that failed on the network are asked again, the others kept
            if code == 0 or not tmp.exists():
                break
            code = _run(settings.scorer + ["-m", "benchmarking.reask_failed", str(tmp), "--nlp", str(nlp), "--ipv4"],
                        REPO, env, folder / f"oneshot{index}.reask{attempt + 1}.log")
        if code != 0 or not tmp.exists():
            raise RuntimeError(f"run_hub_predictions failed (exit {code}), see {folder / f'oneshot{index}.log'}; "
                               "the same command again asks only the failed rows")
        tmp.rename(raw)
        summary = tmp.with_suffix(".summary.json")
        if summary.exists():
            summary.rename(folder / f"oneshot{index}.summary.json")
    code = _run(settings.scorer + ["-m", "benchmarking.through_nlp_parser", str(raw), str(out),
                                   "--nlp", str(nlp)],
                REPO, {"PYTHONDONTWRITEBYTECODE": "1"}, folder / f"oneshot{index}.parse.log")
    if code != 0:
        raise RuntimeError(f"reading the answers through the NLP's parser failed, see {folder}")
    return out


def score(settings: BenchSettings, predictions: Path) -> Path:
    """The official scorer on one predictions file; `<name>_eval.xlsx` next to it."""
    out = predictions.with_name(predictions.stem + "_eval.xlsx")
    if out.exists():
        return out
    env = {"PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "OMP_NUM_THREADS": "3", "MKL_NUM_THREADS": "3"}
    if (Path(os.getenv("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub" /
            "models--cross-encoder--nli-deberta-v3-base").exists():
        env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    tmp = predictions.with_name(predictions.stem + "_eval.partial.xlsx")
    cmd = settings.scorer + ["-m", "benchmarking.evaluate_results", "--key_table_path", str(settings.key_table),
                             "--gold_file_path", str(settings.gold), "--gold_sheet_name", settings.gold_sheet,
                             "--pred_file_path", str(predictions), "--out_file_path", str(tmp),
                             "--out_file_path_sum", str(predictions.with_name(predictions.stem + "_eval-summary.xlsx"))]
    code = _run(cmd, REPO, env, predictions.with_name(predictions.stem + "_eval.log"))
    if code != 0 or not tmp.exists():
        raise RuntimeError(f"the official scorer failed on {predictions} (exit {code})")
    tmp.rename(out)
    return out


def summarise(settings: BenchSettings, evals: list[Path], failures: str | None = None) -> dict:
    cmd = settings.scorer + ["-m", "benchmarking.report", *map(str, evals)]
    if failures:
        cmd += ["--failures", failures]
    done = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    if done.returncode != 0:
        raise RuntimeError(f"benchmarking.report failed: {done.stderr[-2000:]}")
    return json.loads(done.stdout)


def usd_per_oneshot_run(folder: Path) -> list[float]:
    """The list-price USD of each one-shot run in this folder (its runner's summary)."""
    out = []
    for summary in sorted(folder.glob("oneshot*.summary.json")):
        data = json.loads(summary.read_text())
        out.append(round((data.get("prompt_tokens", 0) * 0.15 + data.get("completion_tokens", 0) * 0.60) / 1e6, 3))
    return out


def spend(folder: Path) -> dict:
    """USD and tokens of the official runs in this folder (chat: hub_usage; one-shot: the runner's summary
    at the list price hub_usage uses for gpt-oss-120b, USD 0.15 / 0.60 per million tokens)."""
    usd = 0.0
    tokens = [0, 0]
    for usage in sorted(folder.glob("usage_chat*.json")):
        data = json.loads(usage.read_text())
        usd += data.get("usd") or 0.0
        for model in (data.get("models") or {}).values():
            tokens[0] += model.get("prompt_tokens", 0)
            tokens[1] += model.get("completion_tokens", 0)
    for summary in sorted(folder.glob("oneshot*.summary.json")):
        data = json.loads(summary.read_text())
        tokens[0] += data.get("prompt_tokens", 0)
        tokens[1] += data.get("completion_tokens", 0)
        usd += (data.get("prompt_tokens", 0) * 0.15 + data.get("completion_tokens", 0) * 0.60) / 1e6
    return {"usd": round(usd, 2), "prompt_tokens": tokens[0], "completion_tokens": tokens[1]}


def run_layer(settings: BenchSettings, folder: Path, runs: int, paths=PATHS, log=print,
              nlp: Path | None = None) -> dict:
    """Predict, score and summarise; {path: report of benchmarking.report} plus the spend. `nlp` is the
    central NLP checkout the one-shot is measured on (default: the one next to this repository)."""
    folder.mkdir(parents=True, exist_ok=True)
    for needed in (settings.gold, settings.key_table):
        if not needed.exists():
            raise RuntimeError(f"the official benchmark needs {needed} (see README)")
    result = {"paths": {}}
    for path in paths:
        evals = []
        for index in range(1, runs + 1):
            log(f"[official] {path} run {index}/{runs} ...")
            if path == "chat":
                predictions = predict_chat(settings, folder, index)
            else:
                predictions = predict_oneshot(settings, folder, index, nlp=nlp)
            evals.append(score(settings, predictions))
        result["paths"][path] = summarise(settings, evals, failures="dev")
    result["spend"] = spend(folder)
    if "oneshot" in paths:
        result["nlp"] = str(Path(nlp or settings.nlp_dir))
    (folder / "official.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    return result


def from_files(settings: BenchSettings, files: dict[str, list[Path]]) -> dict:
    """The layer from predictions made elsewhere ({path: [predictions.jsonl, ...]}); scored next to them."""
    result = {"paths": {}}
    for path, predictions in files.items():
        result["paths"][path] = summarise(settings, [score(settings, p) for p in predictions], failures="dev")
    return result
