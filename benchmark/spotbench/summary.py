"""The one-page summary (✅/⚠️/❌ per layer, headline figures against the baseline with the noise
band, the failing cases with the hop where they broke) and the detail tables of a bench run."""

from __future__ import annotations

from .e2e_layer import (ANSWERABLE_ORDER, KIND_ORDER, SetRun, by_answerable, by_area, by_hop, by_kind,
                         failing_rows, figures, flips)

LAYERS = [(1, "data"), (2, "tag list"), (3, "query model (official benchmark)"), (4, "services"),
          (5, "end to end"), (6, "dialogues"), (7, "real prompts")]
MARK = {"ok": "✅", "warn": "⚠️", "fail": "❌", "none": "➖"}
HEADLINE = [("pipeline success", "pipeline_success", "%"), ("IMR perfect", "imr_perfect", "%"),
            ("all conditions kept", "all_conditions_kept", "%"),
            ("result F1", "result_f1", "f"), ("timeouts", "timeouts", "n"),
            ("latency median s", "latency_median", "s"), ("latency p95 s", "latency_p95", "s"),
            ("route calls over 60 s", "route_over_budget", "%")]
JUDGED = (("pipeline_success", "pipeline success"), ("result_f1", "result F1"))
PATH_NAME = {"oneshot": "one-shot", "chat": "chat"}


def fmt(value, kind: str) -> str:
    if value is None:
        return "-"
    if kind == "%":
        return f"{100 * value:.1f}%"
    if kind == "f":
        return f"{value:.3f}"
    if kind == "s":
        return f"{value:.1f}"
    if kind == "pm":   # the official benchmark's percentages are already in percent
        return f"{value:.1f}"
    return f"{value:.3g}" if isinstance(value, float) else str(value)


def cell(figure: dict | None, kind: str) -> str:
    if not figure:
        return "-"
    text = fmt(figure["mean"], kind)
    if figure["min"] != figure["max"]:
        text += f" ({fmt(figure['min'], kind)}–{fmt(figure['max'], kind)})"
    return text


def compare(mine: dict | None, base: dict | None, single: bool = False) -> tuple[str, float | None, float | None]:
    """("better" | "same" | "worse" | "beyond", delta, band): the change against the baseline; "beyond"
    is a drop larger than the noise band (the wider min-max of the two, as `e2e report --vs` marks it);
    with one run on each side (`single`) there is no band (None) and a drop is only "worse"."""
    if not mine or not base or mine.get("mean") is None or base.get("mean") is None:
        return "same", None, None
    delta = mine["mean"] - base["mean"]
    band = None if single else max(mine["max"] - mine["min"], base["max"] - base["min"])
    if delta < -1e-9:
        return ("beyond" if band is not None and -delta > band + 1e-9 else "worse"), delta, band
    return ("better" if delta > 1e-9 else "same"), delta, band


def single_runs(mine: dict | None, base: dict | None) -> bool:
    return (mine or {}).get("runs", 1) <= 1 and (base or {}).get("runs", 1) <= 1


def judge_e2e(mine: dict, base: dict | None) -> tuple[str, list[str]]:
    """The status of one path of one set: ❌ a headline figure fell beyond the noise band; ⚠️ it fell
    with no band to judge it, or there were timeouts or harness errors; ✅ otherwise."""
    if not mine:
        return "none", ["not run"]
    status, notes = "ok", []
    for key, label in JUDGED:
        if (mine.get(key) or {}).get("mean") is None and ((base or {}).get(key) or {}).get("mean") is not None:
            status = "fail"   # nothing scored (every row a harness error): not "the same as the baseline"
            notes.append(f"{label} not scored")
            continue
        verdict, delta, band = compare(mine.get(key), (base or {}).get(key), single_runs(mine, base))
        if verdict == "beyond":
            status = "fail"
            notes.append(f"{label} down beyond the noise band")
        elif verdict == "worse" and band is None:
            status = "warn" if status == "ok" else status
            notes.append(f"{label} down (one run each: no noise band)")
    for key, label in (("timeouts", "timeouts"), ("harness_errors", "harness errors")):
        value = (mine.get(key) or {}).get("mean") or 0
        if value:
            status = "warn" if status == "ok" else status
            notes.append(f"{value:.2g} {label} per run")
    if base is None:
        notes.append("no baseline")
    return status, notes


def judge_official(mine: dict, base: dict | None) -> tuple[str, list[str]]:
    figure = ((mine or {}).get("parts", {}).get("all", {}) or {}).get("perfect match")
    if not figure:
        return "none", ["not run"]
    base_fig = ((base or {}).get("parts", {}).get("all", {}) or {}).get("perfect match")
    verdict, _, band = compare(figure, base_fig, (mine or {}).get("runs", 1) <= 1 and (base or {}).get("runs", 1) <= 1)
    if verdict == "beyond":
        return "fail", ["perfect match down beyond the noise band"]
    if verdict == "worse" and band is None:
        return "warn", ["perfect match down (one run each: no noise band)"]
    return "ok", ([] if base_fig else ["no baseline"])


def worst(statuses: list[str]) -> str:
    for status in ("fail", "warn", "ok"):
        if status in statuses:
            return status
    return "none"


class Report:
    """What a bench run measured, with the baseline's matching parts (None where it has none)."""

    def __init__(self, name: str, kind: str, db: str | None, sets: dict[str, SetRun],
                 bases: dict[str, SetRun | None], official: dict | None, official_base: dict | None,
                 baseline: str | None, offline: dict | None = None, real: dict | None = None, scorer=None,
                 regressions: list[dict] | None = None):
        self.name, self.kind, self.db = name, kind, db
        self.regressions = regressions or []
        self.sets, self.bases = sets, bases
        self.official, self.official_base = official, official_base
        self.baseline, self.offline, self.real, self.scorer = baseline, offline, real, scorer

    # -- statuses -------------------------------------------------------------------------------
    def layer_status(self) -> dict[int, tuple[str, str]]:
        out = {1: ("none", "./bench offline"), 2: ("none", "./bench offline"), 4: ("none", "./bench offline")}
        if self.offline:
            for layer, (status, text) in self.offline.items():
                out[int(layer)] = (status, text)
        if self.official:
            parts, texts = [], []
            for path, data in self.official["paths"].items():
                status, notes = judge_official(data, (self.official_base or {}).get("paths", {}).get(path))
                parts.append(status)
                pm = data["parts"]["all"]["perfect match"]
                texts.append(f"{PATH_NAME.get(path, path)} perfect match {cell(pm, 'pm')}"
                             + (f" ({'; '.join(notes)})" if notes else ""))
            out[3] = (worst(parts), "; ".join(texts))
        elif 3 not in out:
            out[3] = ("none", "not run (./bench full)")
        for layer, names in ((5, ("quick", "dev", "heldout")), (6, ("dialogues",))):
            parts, texts = [], []
            for name in names:
                run = self.sets.get(name)
                if run is None:
                    continue
                base = self.bases.get(name)
                for path in run.paths():
                    status, notes = judge_e2e(figures(run, path), figures(base, path) if base else None)
                    parts.append(status)
                    fig = figures(run, path)
                    texts.append(f"{name} {PATH_NAME.get(path, path)}: success {cell(fig.get('pipeline_success'), '%')}, "
                                 f"F1 {cell(fig.get('result_f1'), 'f')}" + (f" ({'; '.join(notes)})" if notes else ""))
            if parts:
                out[layer] = (worst(parts), "; ".join(texts))
            elif layer not in out:
                out[layer] = ("none", "not run" + (" (./bench full)" if layer == 6 else ""))
        if self.real:
            out[7] = ("ok" if not self.real.get("timeouts") else "warn", self.real.get("text", "ran"))
        elif 7 not in out:
            out[7] = ("none", "optional: ./bench full --real (logged prompts, private)")
        return dict(sorted(out.items()))

    # -- summary --------------------------------------------------------------------------------
    def summary(self, limit: int = 20) -> str:
        lines = [f"# Benchmark {self.name}", "",
                 f"{self.kind}, database {self.db or '-'}; baseline: {self.baseline or 'none'}. "
                 "Noise band = the lowest to highest run; ❌ = a drop beyond it.", "",
                 "| layer | | result |", "|---|---|---|"]
        for number, label in LAYERS:
            status, text = self.layer_status().get(number, ("none", ""))
            lines.append(f"| {number} {label} | {MARK[status]} | {text} |")
        if self.sets:
            lines += ["", "## Headline figures (this run, then the baseline)", "",
                      "| set | path | " + " | ".join(label for label, _, _ in HEADLINE) + " | cases better / worse |",
                      "|---|---|" + "---|" * (len(HEADLINE) + 1)]
            for name, run in self.sets.items():
                base = self.bases.get(name)
                for path in run.paths():
                    mine, theirs = figures(run, path), figures(base, path) if base else {}
                    cells = []
                    for _, key, kind in HEADLINE:
                        text = cell(mine.get(key), kind)
                        if theirs:
                            verdict, _, _ = compare(mine.get(key), theirs.get(key), single_runs(mine, theirs))
                            flag = " ❌" if verdict == "beyond" and key in dict(JUDGED) else ""
                            text += f" / {cell(theirs.get(key), kind)}{flag}"
                        cells.append(text)
                    flip = flips(run, base, path)
                    lines.append(f"| {name} | {PATH_NAME.get(path, path)} | " + " | ".join(cells) +
                                 f" | {len(flip['better'])} / {len(flip['worse'])} |" if base else
                                 f"| {name} | {PATH_NAME.get(path, path)} | " + " | ".join(cells) + " | - |")
        if self.official:
            lines += ["", "## Official benchmark, perfect match (all / dev / held-out; this run, then the baseline)", ""]
            for path, data in self.official["paths"].items():
                base = (self.official_base or {}).get("paths", {}).get(path)
                texts = []
                for part in ("all", "dev", "holdout"):
                    text = cell(data["parts"][part].get("perfect match"), "pm")
                    if base:
                        text += f" / {cell(base['parts'][part].get('perfect match'), 'pm')}"
                    texts.append(text)
                lines.append(f"- {PATH_NAME.get(path, path)} ({data['runs']} runs): " + "; ".join(texts))
        failing = self.failing()
        if self.sets:
            lines += ["", f"## Failing cases ({len(failing)}; every one with its sentence, expected and got in the tables)", ""]
            shown = sorted(failing, key=lambda e: (-e["failed_runs"] / max(1, e["runs"]), e["case_id"]))[:limit]
            for e in shown:
                lines.append(f"- `{e['case_id']}` {e['set']} {PATH_NAME.get(e['path'], e['path'])}, "
                             f"{e['failed_runs']} of {e['runs']} runs, at **{e['hop']}**: {e['reason']}"
                             + (f" (guards {', '.join(e['guards'])})" if e.get("guards") else ""))
            if len(failing) > limit:
                lines.append(f"- and {len(failing) - limit} more (tables.md)")
            worse = [(name, path, case) for name, run in self.sets.items() for path in run.paths()
                     for case in flips(run, self.bases.get(name), path)["worse"]]
            if worse:
                lines += ["", "Worse than the baseline: " + ", ".join(
                    f"`{c}` ({n} {PATH_NAME.get(p, p)})" for n, p, c in worse[:40])]
        if self.offline_text():
            lines += ["", self.offline_text()]
        return "\n".join(lines) + "\n"

    def offline_text(self, limit: int = 25) -> str:
        """The regression cases: how many guard how many fixed bugs, which came back (with the reason),
        which could not run here and why."""
        if not self.regressions:
            return ""
        results = self.regressions
        failed = [r for r in results if r["status"] == "fail"]
        skipped = [r for r in results if r["status"] == "skip"]
        ids = {b for r in results for b in r["bugs"]}
        back = sorted({b for r in failed for b in r["bugs"]})
        lines = [f"## Checks and regression cases ({len(results)}; {len(ids)} fixed bugs by their IDs)", "",
                 f"{len(results) - len(failed) - len(skipped)} pass, {len(failed)} fail, {len(skipped)} not run here."]
        if back:
            lines.append(f"**Came back: {', '.join(back)}.**")
        for r in failed[:limit]:
            lines.append(f"- ❌ layer {r['layer']} `{r['name']}`" + (f" [{', '.join(r['bugs'])}]" if r["bugs"] else "")
                         + f": {r['detail']}")
        if len(failed) > limit:
            lines.append(f"- and {len(failed) - limit} more (bench.json)")
        if skipped:
            reasons: dict[str, int] = {}
            for r in skipped:
                reasons[r["detail"]] = reasons.get(r["detail"], 0) + 1
            lines.append("")
            lines.append("Not run here: " + "; ".join(f"{n} × {why}" for why, n in
                                                       sorted(reasons.items(), key=lambda x: -x[1])[:5]))
        return "\n".join(lines)

    def failing(self) -> list[dict]:
        out = []
        for run in self.sets.values():
            out += failing_rows(run, self.scorer)
        return out

    # -- detail tables --------------------------------------------------------------------------
    def tables(self) -> str:
        lines = [f"# Benchmark {self.name}: detail tables", ""]
        for name, run in self.sets.items():
            base = self.bases.get(name)
            paths = run.paths()
            lines += [f"## {name} (run `{run.run}`, {run.runs} run(s){', baseline `' + base.run + '`' if base else ''})", "",
                      "### By kind of question", "",
                      "| kind | cases | " + " | ".join(f"{PATH_NAME.get(p, p)} success | {PATH_NAME.get(p, p)} F1 | "
                                                     f"{PATH_NAME.get(p, p)} better / worse" for p in paths) + " |",
                      "|---|---|" + "---|---|---|" * len(paths)]
            kinds = by_kind(run, self.scorer, base)
            for kind in KIND_ORDER:
                if kind not in kinds:
                    continue
                cases = max(v["cases"] for v in kinds[kind].values())
                cells = []
                for p in paths:
                    v = kinds[kind].get(p)
                    if not v:
                        cells.append("- | - | -")
                        continue
                    bw = f"{len(v['better'])} / {len(v['worse'])}" if base else "-"
                    if v["worse"]:
                        bw += " (" + ", ".join(v["worse"]) + ")"
                    cells.append(f"{fmt(v['success'], '%')} | {fmt(v['f1'], 'f')} | {bw}")
                lines.append(f"| {kind} | {cases} | " + " | ".join(cells) + " |")
            lines += ["", "### Answerable, partly answerable, unanswerable (G4)", "",
                      "| group | cases | " + " | ".join(f"{PATH_NAME.get(p, p)} success | {PATH_NAME.get(p, p)} F1 | "
                                                      f"{PATH_NAME.get(p, p)} limit stated" for p in paths) + " |",
                      "|---|---|" + "---|---|---|" * len(paths)]
            groups = by_answerable(run, self.scorer)
            for group in ANSWERABLE_ORDER:
                if group not in groups:
                    continue
                cases = max(v["cases"] for v in groups[group].values())
                cells = []
                for p in paths:
                    v = groups[group].get(p)
                    cells.append("- | - | -" if not v else
                                 f"{fmt(v['success'], '%')} | {fmt(v['f1'], 'f')} | {fmt(v['limit_stated'], '%')}")
                lines.append(f"| {group} | {cases} | " + " | ".join(cells) + " |")
            lines += ["", "### By the hop where it broke (rows over all runs; cases)", "",
                      "| hop | " + " | ".join(PATH_NAME.get(p, p) for p in paths) + " |", "|---|" + "---|" * len(paths)]
            for hop, per in by_hop(run).items():
                cells = [f"{per[p]['rows']}: {', '.join(per[p]['cases'])}" if p in per else "-" for p in paths]
                lines.append(f"| {hop} | " + " | ".join(cells) + " |")
            lines += ["", "### By area and script", "",
                      "| area | script | " + " | ".join(f"{PATH_NAME.get(p, p)} cases | success | F1" for p in paths) + " |",
                      "|---|---|" + "---|---|---|" * len(paths)]
            for (region, script), per in by_area(run, self.scorer).items():
                cells = [f"{per[p]['cases']} | {fmt(per[p]['success'], '%')} | {fmt(per[p]['f1'], 'f')}" if p in per
                         else "- | - | -" for p in paths]
                lines.append(f"| {region} | {script} | " + " | ".join(cells) + " |")
            lines.append("")
        if self.official:
            lines += ["## Official benchmark by part of the query (mean of the runs; dev / held-out / all)", ""]
            paths = list(self.official["paths"])
            lines += ["| part | figure | " + " | ".join(PATH_NAME.get(p, p) for p in paths) + " |",
                      "|---|---|" + "---|" * len(paths)]
            first = self.official["paths"][paths[0]]["parts"]["all"]
            labels = list(dict.fromkeys(l for p in paths for l in self.official["paths"][p]["parts"]["all"]))
            groups = ["all", "areas", "entities", "properties", "relations", "spatial terms", "kind of sentence"]
            for group in groups:
                for label in labels:
                    info = next((self.official["paths"][p]["parts"]["all"].get(label) for p in paths
                                 if label in self.official["paths"][p]["parts"]["all"]), None)
                    if not info or info["group"] != group or label == "sentences":
                        continue
                    kind = "n" if label.startswith(("missing", "hallucinated")) else "pm"
                    cells = []
                    for p in paths:
                        parts = self.official["paths"][p]["parts"]
                        cells.append(" / ".join(fmt((parts[part].get(label) or {}).get("mean"), kind)
                                                for part in ("dev", "holdout", "all")))
                    lines.append(f"| {group} | {label} | " + " | ".join(cells) + " |")
            del first
            lines.append("")
        failing = self.failing()
        if failing:
            lines += ["## Failing cases (the first failing run of each; its IMRs in failures.jsonl)", "",
                      "| set | path | case | kind | failed runs | hop | reason | sentence | expected | got |",
                      "|---|---|---|---|---|---|---|---|---|---|"]
            for e in failing:
                row = [e["set"], PATH_NAME.get(e["path"], e["path"]), e["case_id"], e["kind"],
                       f"{e['failed_runs']} of {e['runs']}", e["hop"], e["reason"], e["sentence"], e["expected"], e["got"]]
                lines.append("| " + " | ".join(str(x).replace("|", "/") for x in row) + " |")
        if self.official:
            for path, data in self.official["paths"].items():
                rows = (data.get("failures") or {}).get("rows") or []
                if rows:
                    lines += ["", f"### Official benchmark, {PATH_NAME.get(path, path)}: dev sentences without a perfect "
                              f"match in run 1 ({len(rows)}; the held-out part is for the scores)", ""]
                    for r in rows:
                        lines.append(f"- {r['sentence']}")
        return "\n".join(lines) + "\n"
