"""The package for the team: everything needed to decide on the change list and to apply the answer.

    python -m bundle_lab.team        # writes data/work/bundles/team/

Contents of `data/work/bundles/team/`:
- `changes.xlsx`: the change list with an empty `team_decision` column and the sheets "How to
  decide", "summary" (rows by kind and trial verdict), "drops" (the rows the trial would drop or
  that it kept with mixed results, with the dev phrases behind each verdict), "depends_on" (rows
  that build on an earlier row and become stale when that row is rejected) and "README" (columns);
  the column `depends_on` gives the same per row;
- `candidate_trial_keep.xlsx`: the trial's kept candidate (session 7), a ready sheet to try;
- `import_proposal.md` / `.xlsx`: the keys the database import would need (session 6);
- `search_proposals.md` / `search_exp.xlsx`: the search-side proposals (session 8,
  `bundle_lab.search_exp report`) and `tagsearch_fusion.py`, the drop-in for the tag search API;
- `trial.xlsx`: the trial's runs and per-row figures (session 7);
- `README.md`: how to apply accepted rows and rebuild the index.
Dependencies are found from the rows: a row depends on an earlier one when it edits the same
bundle's field and its `before` holds items only that row wrote, or when it edits a bundle a
split / new row creates; each one found is confirmed by applying all rows but that one.
"""

from __future__ import annotations

import argparse
import os
import shutil
from collections import Counter
from pathlib import Path

import pandas as pd

from .changes import BASE_SHEET, CHANGES_XLSX, COLUMN_HELP, new_id, read_changes, split_items

ROOT = Path(os.environ.get("SPOT_CHATBOT_DIR") or Path(__file__).resolve().parents[2] / "api" / "tools" / "chat")   # the chat scripts (data/work, spot_api.chat)
BUNDLES = ROOT / "data" / "work" / "bundles"
TEAM = BUNDLES / "team"
SESSION8 = ROOT / "data" / "work" / "session8"

HOW_TO_DECIDE = [
    ("1", "Read the row: kind, bundle_name, before -> after, evidence (taginfo counts, wiki / iD, user prompt counts)."),
    ("2", "Look at trial_verdict: 'keep' made no dev phrase of the retrieval test worse or was not judged on it; "
          "'drop' means the dev score of the retrieval test was higher without the row (no tolerance: even a small "
          "loss drops a row); 'keep (mixed)' is worse strict, better when the new bundles count as right. "
          "The sheet 'drops' lists the phrases behind each drop."),
    ("3", "needs_import: the row's tags use keys the documented 47-key import does not keep. Accepting it changes "
          "nothing in the chat's answers until the import keeps the key (import_proposal.md); the row can still be "
          "accepted now, so it works once the import changes."),
    ("4", "needs_query: the row also needs new logic in the query API (e.g. evaluating opening_hours)."),
    ("5", "depends_on: the row builds on the listed rows. Decide those first: if one of them is rejected, this row "
          "no longer applies (the apply tool stops, or leaves it out with --skip-stale)."),
    ("6", "Write accept, reject or change (with the change in a comment) into team_decision. Anything that does "
          "not start with 'accept' counts as not accepted."),
    ("7", "Apply: python -m bundle_lab.apply --changes data/work/bundles/team/changes.xlsx "
          "--out data/work/bundles/team/accepted.xlsx (see README.md), then rebuild the index from that sheet."),
    ("note", "Retrieval figures: dev part only decided; held-out figures are in trial.xlsx. The official benchmark "
             "showed no change beyond its noise (72.8 -> 72.8 perfect match over 3 runs each), so the decision rests "
             "on the evidence and the retrieval test."),
]


def drop_note(team: pd.DataFrame) -> str:
    """Plain words on what the trial's drop rule hits: fixes of the sheet's own format and spelling, and
    rows users asked for. The rule is strict (no tolerance, dev phrases only, often one to three
    phrases), so 'drop' is a flag to look at, not a recommendation to reject."""
    verdict = team["trial_verdict"].astype(str)
    drops = team[verdict.str.startswith("drop")]
    if drops.empty:
        return "The trial dropped no row."
    fixes = drops[drops["kind"] == "fix"]
    asked = drops[drops["evidence"].astype(str).str.contains(r"users: '", regex=True)]
    asked = asked[asked["kind"].isin(["new_core", "new_property"])]

    def ids(df):
        return ", ".join(f"{r['id']} ({str(r['bundle_name']).strip()})" for r in df.to_dict(orient="records"))

    parts = [f"'drop' is a flag, not a recommendation to reject: the rule has no tolerance, decides on dev phrases "
             f"only, and {len(drops)} rows were dropped, many on one to three phrases (sheet 'drops'). Some drops are "
             f"artifacts of the test: a phrase labelled with the nearest old bundle before the new one existed "
             f"counts as a miss when the new bundle answers it."]
    if len(fixes):
        parts.append(f"It drops fixes of the sheet's own format or spelling, which are right whatever the score: "
                     f"{ids(fixes)}.")
    if len(asked):
        parts.append(f"It drops new bundles that users asked for (prompt counts in the evidence): {ids(asked)}.")
    parts.append("candidate_trial_keep.xlsx leaves all drop rows out; accept the ones you want by hand.")
    return " ".join(parts)


def dependencies(rows: list[dict]) -> dict[str, list[str]]:
    """row id -> earlier row ids it builds on (static check; see the module docstring)."""
    created = {new_id(r["id"]): r["id"] for r in rows if r["kind"] in ("split", "new_core", "new_property")}
    out: dict[str, list[str]] = {}
    for j, y in enumerate(rows):
        deps = []
        bundle, field = str(y.get("bundle_index") or ""), str(y.get("field") or "")
        if bundle in created and created[bundle] != y["id"]:
            deps.append(created[bundle])
        if field in ("descriptors", "tags") and bundle:
            needed = {i.lower() for i in split_items(y.get("before"), field)}
            if needed:
                for x in rows[:j]:
                    same = bundle in (str(x.get("bundle_index") or ""), str(x.get("target_index") or ""))
                    if same and str(x.get("field") or "") in (field, "bundle") and x["kind"] != "remove":
                        wrote = {i.lower() for i in split_items(x.get("after"), field)} if x.get("field") == field else set()
                        if x["kind"] == "split":
                            wrote |= {i.lower() for line in str(x.get("after") or "").splitlines()
                                      if line.startswith(f"{field}:") for i in split_items(line.split(":", 1)[1], field)}
                        if needed & wrote:
                            deps.append(x["id"])
        if deps:
            out[y["id"]] = sorted(set(deps), key=[r["id"] for r in rows].index)
    return out


def confirm(rows: list[dict], deps: dict[str, list[str]], base: pd.DataFrame) -> dict[str, list[str]]:
    """Keep only dependencies that the apply engine confirms (leaving out the earlier row makes the later one stale)."""
    from .apply import apply_selected
    confirmed: dict[str, list[str]] = {}
    for x in sorted({d for ds in deps.values() for d in ds}):
        result = apply_selected(base, [r for r in rows if r["id"] != x], skip_stale=True)
        stale = {rid for rid, _ in result.skipped}
        for y, ds in deps.items():
            if x in ds and y in stale:
                confirmed.setdefault(y, []).append(x)
        for y in stale - set(deps):           # found by the engine only
            confirmed.setdefault(y, []).append(x)
    return confirmed


def build(out: Path = TEAM) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    changes = read_changes(CHANGES_XLSX)
    rows = changes.to_dict(orient="records")
    base = pd.read_excel(BASE_SHEET)
    deps = confirm(rows, dependencies(rows), base)
    team = changes.copy()
    team["team_decision"] = ""
    team.insert(team.columns.get_loc("team_decision"), "depends_on", [", ".join(deps.get(i, [])) for i in team["id"]])
    verdict = team["trial_verdict"].astype(str).str.split(":").str[0].str.strip()
    summary = pd.crosstab(team["kind"], verdict, margins=True, margins_name="all")
    summary["needs_import"] = team.assign(n=team["needs_import"].astype(str).str.strip() != "").groupby("kind")["n"].sum()
    summary.loc["all", "needs_import"] = summary["needs_import"].drop("all").sum()
    trial_rows = pd.read_excel(BUNDLES / "trial.xlsx", sheet_name="rows")
    drops = trial_rows[trial_rows["trial_verdict"].astype(str).str.startswith(("drop", "keep (mixed)"))]
    drops = drops.merge(team[["id", "bundle_index", "before", "after", "evidence", "needs_import"]], on="id", how="left",
                        suffixes=("", "_row"))
    dep_table = pd.DataFrame([{"row": y, "builds_on": ", ".join(ds)} for y, ds in deps.items()])
    help_rows = list(COLUMN_HELP.items()) + [("depends_on", "rows this row builds on: decide them first")]
    with pd.ExcelWriter(out / "changes.xlsx", engine="openpyxl") as xw:
        team.to_excel(xw, sheet_name="changes", index=False)
        pd.DataFrame(HOW_TO_DECIDE + [("drops", drop_note(team))], columns=["step", "what to do"]).to_excel(
            xw, sheet_name="How to decide", index=False)
        summary.to_excel(xw, sheet_name="summary")
        drops.to_excel(xw, sheet_name="drops", index=False)
        dep_table.to_excel(xw, sheet_name="depends_on", index=False)
        pd.DataFrame(help_rows, columns=["column", "meaning"]).to_excel(xw, sheet_name="README", index=False)
    copies = {BUNDLES / "candidates" / "trial_keep.xlsx": "candidate_trial_keep.xlsx",
              BUNDLES / "import_proposal.md": "import_proposal.md", BUNDLES / "import_proposal.xlsx": "import_proposal.xlsx",
              BUNDLES / "trial.xlsx": "trial.xlsx", SESSION8 / "search_exp.xlsx": "search_exp.xlsx",
              Path(__file__).parent / "tagsearch_fusion.py": "tagsearch_fusion.py"}
    for src, name in copies.items():
        if src.exists():
            shutil.copy2(src, out / name)
    (out / "README.md").write_text(README.replace("{drop_note}", drop_note(team)), encoding="utf-8")
    counts = {"rows": len(team), "with_dependency": len(deps), "drops_sheet": len(drops),
              "verdicts": dict(Counter(verdict)), "files": sorted(p.name for p in out.iterdir())}
    print(counts)
    return counts


README = """# Tag bundle change list: package for the team

Proposals only: the canonical bundle sheet, the live tag search, the import and the query API are
unchanged. Everything here was measured on a local copy of the tag search (`bundle_lab`).

## Files

- `changes.xlsx`: one proposed edit per row (334 rows), with evidence, `needs_import`, `needs_query`,
  risk, the retrieval trial's result and verdict, `depends_on`, and an empty `team_decision`.
  Sheets: "How to decide" (start here), "summary", "drops" (rows the trial would drop, with the
  phrases behind it), "depends_on", "README" (columns).
- `candidate_trial_keep.xlsx`: the sheet with every row the trial kept (301 rows, 896 bundles),
  ready to try as it is.

On the trial's drops: {drop_note}
- `import_proposal.md` / `.xlsx`: database import keys the new bundles need, ranked by the bundles
  they unblock, with the expected growth of the database.
- `search_proposals.md`, `search_exp.xlsx`, `tagsearch_fusion.py`: proposals for the tag search
  itself (score fusion, embedding model, one vector per bundle), measured on the same test.
- `trial.xlsx`: the trial's runs and per-row figures.

## Apply the accepted rows

From the root of the Spot-Chatbot repository (branch `bundles-images-plan`), with the base sheet
in `data/work/bundles/base.xlsx` (a copy of the benchmark key table
`SPOT_OSM-tag-bundles-UPDATED-workInProgress.xlsx`, 833 bundles):

```bash
# rows whose team_decision starts with "accept"
python -m bundle_lab.apply --changes data/work/bundles/team/changes.xlsx --out data/work/bundles/team/accepted.xlsx
# a row that builds on a rejected row stops the run with its id; to leave such rows out instead:
python -m bundle_lab.apply --changes data/work/bundles/team/changes.xlsx --out data/work/bundles/team/accepted.xlsx --skip-stale
```

The output keeps the sheet's columns and sheet name, so it can replace the bundle sheet wherever
the old one is read (the chat's `data/SPOT_OSM-tag-bundles.xlsx`, the benchmark's key table, the
CSV the tag search index is made from).

## Rebuild the index and check it

```bash
python -m bundle_lab.retrieval run data/work/bundles/team/accepted.xlsx --name accepted   # local index + scores (~60 s)
python -m bundle_lab.index serve --name accepted     # local tag search on http://127.0.0.1:5081/search_osm_tag_v2
SPOT_TAG_SEARCH_URL=http://127.0.0.1:5081/search_osm_tag_v2 SPOT_BUNDLES_PATH=data/work/bundles/team/accepted.xlsx \\
    python evaluate.py --jsonl ... --no-cache        # the chat against it (see the repository README)
python -m bundle_lab.index down
```

For the live service: write the accepted sheet as the CSV the tag search is indexed from (UTF-8:
the current CSV was read as latin-1 and has encoding damage, change row L170), build the index
file with `tags_to_imr.py`, and index it with the tag search's `scripts/index_manual_mapping.sh`
into a new index, then switch `MANUAL_MAPPING` to it (no downtime, and the old index stays for a
rollback). Rows marked `needs_import` only take effect once the import keeps their keys.
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(TEAM))
    build(Path(parser.parse_args().out))


if __name__ == "__main__":
    main()
