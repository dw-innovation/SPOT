"""The image does not run uvicorn with --reload."""

from pathlib import Path


def test_no_reload_in_the_image():
    command = [line for line in (Path(__file__).resolve().parents[4] / "Dockerfile").read_text().splitlines()
               if line.startswith("CMD")]
    assert command and "--reload" not in command[-1] and "uvicorn spot_api.main:app" in command[-1]
