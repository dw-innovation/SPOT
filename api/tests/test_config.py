from spot_api.common import config
from spot_api.common.config import Settings, flag, number, read


def test_defaults_need_nothing_set():
    s = Settings.load({})
    assert (s.mongo_uri, s.mongo_timeout_ms, s.health_timeout, s.log_level, s.log_file) == (None, 5000, 5.0, "INFO", None)
    assert s.problems == () and s.aliases_used == ()


def test_the_name_wins_over_its_alias_and_the_alias_is_reported():
    s = Settings.load({"SPOT_MONGO_URI": "mongodb://new", "MONGO_URI": "mongodb://old"})
    assert s.mongo_uri == "mongodb://new" and s.aliases_used == ()
    s = Settings.load({"MONGO_URI": "mongodb://old", "MONGO_DB_NAME": "spot", "MONGO_COLLECTION_NAME": "logs",
                       "MONGODB_SERVER_SELECTION_TIMEOUT_MS": "1500", "HEALTH_TIMEOUT_SECONDS": "2.5", "LOG_LEVEL": "debug"})
    assert (s.mongo_uri, s.mongo_db, s.mongo_collection, s.mongo_timeout_ms, s.health_timeout, s.log_level) == (
        "mongodb://old", "spot", "logs", 1500, 2.5, "DEBUG")
    assert "MONGO_URI -> SPOT_MONGO_URI" in s.aliases_used and len(s.aliases_used) == 6


def test_an_empty_value_is_not_set():
    assert read({"A": "  ", "B": "x"}, "A", "d", aliases=("B",)) == "x"
    assert read({"A": ""}, "A", "d", aliases=()) == "d"


def test_bad_values_are_problems_not_exceptions():
    s = Settings.load({"SPOT_MONGO_TIMEOUT_MS": "soon", "SPOT_HEALTH_TIMEOUT_SECONDS": "-1", "SPOT_LOG_LEVEL": "loud"})
    assert len(s.problems) == 3
    assert "SPOT_MONGO_TIMEOUT_MS='soon' is not a whole number" in " ".join(s.problems)
    assert s.mongo_timeout_ms == 5000 and s.log_level == "INFO"


def test_number_rules_of_the_chat_settings():
    problems = []
    assert number("nan", "X", problems=problems, default=1.0) == 1.0
    assert number("inf", "X", problems=problems, default=1.0) == 1.0
    assert number("0", "X", problems=problems, default=1.0) == 1.0
    assert number("0", "X", allow_zero=True, problems=problems, default=1.0) == 0.0
    assert len(problems) == 3


def test_flag():
    assert flag("Yes") and flag("1") and not flag("off") and not flag(None) and flag(None, True)


def test_settings_are_read_on_first_use_and_again_after_a_reset(monkeypatch):
    monkeypatch.setenv("SPOT_LOG_LEVEL", "ERROR")
    assert config.get_settings().log_level == "ERROR"
    monkeypatch.setenv("SPOT_LOG_LEVEL", "DEBUG")
    assert config.get_settings().log_level == "ERROR"
    config.reset_settings()
    assert config.get_settings().log_level == "DEBUG"
