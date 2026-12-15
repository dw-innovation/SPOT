"""benchmarking.stability counts the rows right in every run, wrong in every run and flaky, per part (invented
eval files, which had no test)."""

import pandas as pd

from benchmarking.report import is_holdout
from benchmarking.stability import stability


def _sentences():
    dev, held = [], []
    n = 0
    while len(dev) < 3 or len(held) < 1:
        sentence = f"invented sentence number {n}"
        (held if is_holdout(sentence) else dev).append(sentence)
        n += 1
    return dev[:3], held[:1]


def _write(path, matches: dict) -> str:
    frame = pd.DataFrame({"sentence": list(matches), "is_perfect_match": list(matches.values())})
    frame.to_excel(path)
    return str(path)


def test_right_in_all_flaky_and_wrong_per_part(tmp_path):
    (a, b, c), (h,) = _sentences()
    runs = [
        {a: True, b: True, c: False, h: True},
        {a: True, b: False, c: False, h: True},
        {a: True, b: True, c: False, h: True},
    ]
    paths = [_write(tmp_path / f"chat{i}_eval.xlsx", run) for i, run in enumerate(runs)]
    out = stability(paths)
    assert out["dev"]["sentences"] == 3
    assert (out["dev"]["right_in_all"], out["dev"]["flaky"], out["dev"]["wrong_in_all"]) == (1, 1, 1)
    assert out["dev"]["mean"] == round(5 / 9 * 100, 1)
    assert out["holdout"] == {"sentences": 1, "mean": 100.0, "right_in_all": 1, "wrong_in_all": 0, "flaky": 0,
                              "right_in_all_pct": 100.0}
    assert out["all"]["right_in_all"] == 2 and out["all"]["sentences"] == 4


def test_a_sentence_missing_from_one_run_is_left_out(tmp_path):
    (a, b, _), _ = _sentences()
    paths = [_write(tmp_path / "r1.xlsx", {a: True, b: True}), _write(tmp_path / "r2.xlsx", {a: True})]
    assert stability(paths)["dev"]["sentences"] == 1
