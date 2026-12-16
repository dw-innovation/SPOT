"""The node CTE selects set_id once (it was selected twice, two columns of one name)."""

from flask import g

from lib.ctes.construct_nwrs import construct_nwr_cte


def test_set_id_once(monkeypatch):
    import app as app_module

    monkeypatch.setenv("TABLE_VIEW", "planet")
    node = {"id": 0, "name": "cafe", "type": "nwr",
            "filters": [{"key": "amenity", "operator": "=", "value": "cafe"}]}
    with app_module.app.app_context():
        g.area, g.utm = {"type": "bbox", "bbox": [7, 50, 7.1, 50.1]}, 32632
        text = repr(construct_nwr_cte(node))
    assert text.count("AS set_id") == 1
