"""Run an old service's own tests against the API.

    python tests/legacy/run.py --list
    python tests/legacy/run.py <tagsearch|query|nlp|chat> [pytest arguments]

It starts pytest in the suite's folder (`tests/legacy/<service>/`, which has its own pytest.ini, so that the API's own
conftest does not apply), with `api/` and this folder on PYTHONPATH and the service's aliases in SPOT_LEGACY_ALIASES (see `services.py`). Without arguments it runs the arguments of the
service's workflow. The exit code is pytest's.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
API = HERE.parents[1]
ROOT = API.parent
sys.path.insert(0, str(HERE.parent))

from legacy.services import SERVICES  # noqa: E402


def command(service: str, extra: list[str], root: Path = ROOT) -> tuple[list[str], dict, Path]:
    spec = SERVICES[service]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(API), str(API / "tools"), str(HERE)] + [str(root / path) for path in spec.paths]
                                        + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    env["SPOT_LEGACY_ALIASES"] = json.dumps(spec.aliases)
    env["SPOT_LEGACY_COMPAT"] = spec.compat
    env["SPOT_LEGACY_FRESH"] = spec.fresh
    args = list(extra) if extra else list(spec.pytest_args)
    args += [f"--deselect={test}" for test in spec.deselect] if not extra else []
    return [sys.executable, "-m", "pytest", "-p", "legacy_shim", *args], env, root / spec.folder


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "--list"):
        for name, spec in SERVICES.items():
            print(f"{name:10} {spec.folder:36} python {spec.python}  aliases: {len(spec.aliases)}")
        return 0
    if argv[0] not in SERVICES:
        print(f"unknown service {argv[0]!r}; one of: {', '.join(SERVICES)}", file=sys.stderr)
        return 2
    cmd, env, cwd = command(argv[0], argv[1:])
    return subprocess.call(cmd, cwd=cwd, env=env)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
