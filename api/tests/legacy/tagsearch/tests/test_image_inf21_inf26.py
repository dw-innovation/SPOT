"""The image runs as a fixed non-root user and has a health check that needs no
token (the health route is open)."""
from pathlib import Path

DOCKERFILE = (Path(__file__).resolve().parents[4] / "Dockerfile").read_text(encoding="utf-8")  # api/Dockerfile: the one image


def test_the_image_does_not_run_as_root():
    lines = [line.strip() for line in DOCKERFILE.splitlines()]
    assert any(line.startswith("RUN useradd") and "--uid 10001" in line for line in lines)
    assert "USER app" in lines
    last_cmd = max(i for i, line in enumerate(lines) if line.startswith(("CMD", "ENTRYPOINT")))
    assert lines.index("USER app") < last_cmd, "the user is set before the service starts"


def test_the_image_has_a_health_check_on_the_open_route():
    assert "HEALTHCHECK" in DOCKERFILE
    assert "/live" in DOCKERFILE   # the one image checks /live, which asks no dependency; /health asks them all and needs no token


def test_the_health_check_follows_port_and_there_is_no_access_log():
    # the check hard-coded 8080 while the service reads PORT; the access log's lines
    # carry the searched word in the query string.
    assert "os.environ.get('PORT', '8080')" in DOCKERFILE
    assert "--no-access-log" in DOCKERFILE
