"""One-shot plan, session 1: `./bench official` (the official layer alone, on a given NLP checkout)
and `./bench ab-export` (the NLP's app/ and data/ at a commit, read-only, for a same-hour A/B)."""

import json
import subprocess
from pathlib import Path

import pytest

from spotbench import cli, official
from spotbench.config import BenchSettings


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def nlp_repo(tmp_path):
    repo = tmp_path / "nlp"
    (repo / "app").mkdir(parents=True)
    (repo / "data").mkdir()
    (repo / "tests").mkdir()
    (repo / "app" / "hints.py").write_text("def user_message(s):\n    return 'v1 ' + s\n")
    (repo / "data" / "prompt.txt").write_text("PROMPT v1")
    (repo / "tests" / "t.py").write_text("x = 1\n")
    git(repo, "init", "-q")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@invalid", "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@invalid", "commit", "-q", "-m", "v1")
    first = git(repo, "rev-parse", "HEAD")
    (repo / "data" / "prompt.txt").write_text("PROMPT v2")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@invalid", "commit", "-q", "-am", "v2")
    (repo / "data" / "prompt.txt").write_text("PROMPT v3, not committed")
    return repo, first


def test_ab_export_writes_app_and_data_at_the_commit(nlp_repo, tmp_path):
    repo, first = nlp_repo
    out = tmp_path / "before"
    assert cli.ab_export(repo, first[:8], out) == first
    assert (out / "data" / "prompt.txt").read_text() == "PROMPT v1"
    assert (out / "app" / "hints.py").exists()
    assert not (out / "tests").exists()
    assert (out / "EXPORTED_FROM").read_text().split()[0] == first
    # the checkout is not touched: its branch, its uncommitted change
    assert git(repo, "status", "--short") == "M data/prompt.txt"
    assert (repo / "data" / "prompt.txt").read_text() == "PROMPT v3, not committed"
    assert git(repo, "worktree", "list").count("\n") == 0


def test_ab_export_again_is_the_same_and_another_commit_is_refused(nlp_repo, tmp_path):
    repo, first = nlp_repo
    out = tmp_path / "before"
    cli.ab_export(repo, first, out)
    assert cli.ab_export(repo, first, out) == first
    with pytest.raises(SystemExit):
        cli.ab_export(repo, "HEAD", out)
    with pytest.raises(SystemExit):
        cli.ab_export(repo, "no-such-ref", tmp_path / "x")


def test_the_oneshot_runner_is_given_the_nlp_folder(tmp_path, monkeypatch):
    settings = BenchSettings(root=tmp_path, chatbot=tmp_path / "chat", work=tmp_path / "work", scorer=["py"])
    calls = []

    def run(cmd, cwd, env, log):
        calls.append(cmd)
        if "benchmarking.run_hub_predictions" in cmd:
            Path(cmd[cmd.index("--out_file_path") + 1]).write_text("{}\n")
        if "benchmarking.through_nlp_parser" in cmd:
            Path(cmd[cmd.index("benchmarking.through_nlp_parser") + 2]).write_text("{}\n")
        return 0

    monkeypatch.setattr(official, "_run", run)
    official.predict_oneshot(settings, tmp_path, 1, nlp=tmp_path / "export")
    predict, parse = calls
    assert predict[predict.index("--nlp") + 1] == str(tmp_path / "export")
    assert "--prompt_file" not in predict
    assert parse[parse.index("--nlp") + 1] == str(tmp_path / "export")
    calls.clear()
    (tmp_path / "default").mkdir()
    official.predict_oneshot(settings, tmp_path / "default", 1)
    assert calls[0][calls[0].index("--nlp") + 1] == str(tmp_path / "kid2-spot-central-nlp-api")


def test_official_command_runs_only_its_layer(tmp_path, monkeypatch, capsys):
    settings = BenchSettings(root=tmp_path, chatbot=tmp_path / "chat", work=tmp_path / "work", scorer=["py"])
    export = tmp_path / "export"
    (export / "data").mkdir(parents=True)
    (export / "data" / "prompt.txt").write_text("P")
    seen = {}

    def run_layer(settings, folder, runs, paths, log, nlp):
        seen.update(runs=runs, paths=paths, nlp=nlp)
        folder.mkdir(parents=True, exist_ok=True)
        part = lambda m: {"perfect match": {"mean": m, "min": m - 1, "max": m + 1}}
        return {"paths": {"oneshot": {"runs": runs, "parts": {"all": part(67.3), "dev": part(67.0),
                                                               "holdout": part(67.9)}}},
                "spend": {"usd": 1.8}, "nlp": str(nlp)}

    monkeypatch.setattr(official, "run_layer", run_layer)
    monkeypatch.setattr(cli, "stack_healthy", lambda: False)
    monkeypatch.setattr(cli, "ensure_stack", lambda db: pytest.fail("the official one-shot needs no stack"))
    args = cli.argparse.Namespace(name="o1", path="oneshot", runs=3, nlp=str(export))
    assert cli.cmd_official(args, settings) == 0
    assert seen == {"runs": 3, "paths": ("oneshot",), "nlp": export.resolve()}
    out = capsys.readouterr().out
    assert "official oneshot: 67.3 (66.3-68.3; dev 67.0, held-out 67.9), 3 runs" in out
    record = json.loads((settings.run_dir("o1") / "bench.json").read_text())
    assert record["kind"] == "official" and record["official"] == "bench/o1/official"
    # the chat needs the stack's tag search
    with pytest.raises(SystemExit):
        cli.cmd_official(cli.argparse.Namespace(name="o2", path="both", runs=3, nlp=None), settings)
    # a folder without a prompt is refused before any hub call
    with pytest.raises(SystemExit):
        cli.cmd_official(cli.argparse.Namespace(name="o3", path="oneshot", runs=3, nlp=str(tmp_path)), settings)


def test_usd_per_oneshot_run(tmp_path):
    (tmp_path / "oneshot1.summary.json").write_text(json.dumps({"prompt_tokens": 1_000_000, "completion_tokens": 100_000}))
    (tmp_path / "oneshot2.summary.json").write_text(json.dumps({"prompt_tokens": 2_000_000, "completion_tokens": 0}))
    assert official.usd_per_oneshot_run(tmp_path) == [0.21, 0.3]


def test_the_parser_accepts_the_commands():
    with pytest.raises(SystemExit) as done:
        cli.main(["official", "--path", "neither"])
    assert done.value.code == 2
