"""A box 180° wide or more is measured in slices: a ring that runs once round the globe measured a fraction of its size
(an old bug, fixed)."""

import pytest

from tests.test_db_queries import BBOX, leaf, node, run

CASTLE = node(0, "castle", leaf("historic", "castle"))


@pytest.mark.parametrize("box, expected_km2", [([-180, -60, 180, 60], 441.7e6), ([-180, -60, 0, 60], 220.9e6),
                                               ([-540, -60, 540, 60], 441.7e6)])
def test_db_a_wide_box_is_measured_whole(db_client, box, expected_km2):
    answer = run(db_client, [CASTLE], area={"type": "bbox", "bbox": box})
    body = answer.get_json()
    # the box holds a few castles at most, so it runs or is refused with its size; either way the size is right
    km2 = (body.get("areaKm2") or body.get("counted", {}).get("areaKm2")) if isinstance(body, dict) else None
    assert km2 is not None, body
    assert km2 == pytest.approx(expected_km2, rel=0.03)
