"""Where `./bench` finds its inputs and puts its outputs. Every value can be set by an environment
variable; the defaults match the e2e harness (`e2e/config.py`) and the local stack (`e2e/stack.sh`).

    LODESTAR_ROOT        the folder with the service checkouts      (default: this repository's parent)
    SPOT_CHATBOT_DIR     the chat's scripts (api/tools/chat: evaluate.py, its .env gives LLM_*; they run the chat's official predictions)
    LODESTAR_WORK        data and outputs                           (default: $SPOT_CHATBOT_DIR/data/work)
    BENCH_GOLD           the official gold sheet (.xlsx)            (default: $SPOT_CHATBOT_DIR/data/goldstandard_testing_dataset.xlsx)
    BENCH_GOLD_SHEET     its sheet                                  (default: descriptor_updates_13052026)
    BENCH_KEY_TABLE      the tag list the official scorer reads (default: the one list,
                         $LODESTAR_ROOT/kid2-spot-osm-tag-search-api/datasets/SPOT_OSM-tag-bundles.csv)
    BENCH_SCORER_PYTHON  a Python with benchmarking/requirements.txt (default: uv builds one, Python 3.11)
    BENCH_ONESHOT_MODEL  the one-shot model on the LLM hub          (default: GPT-oss-120b, the NLP's production model)
    BENCH_WORKERS        parallel requests of the official runners  (default: 4)
"""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATABASES = ("osm_full", "osm_prod")
DEFAULT_DB = "osm_full"


def _env(name: str, default) -> str:
    return os.getenv(name) or str(default)


@dataclass
class BenchSettings:
    root: Path = field(default_factory=lambda: Path(_env("LODESTAR_ROOT", REPO.parent)))
    chatbot: Path = None
    work: Path = None
    gold: Path = None
    gold_sheet: str = None
    key_table: Path = None
    scorer: list[str] = None
    oneshot_model: str = None
    workers: int = 4

    def __post_init__(self) -> None:
        self.chatbot = self.chatbot or Path(_env("SPOT_CHATBOT_DIR", self.root / "api" / "tools" / "chat"))
        self.work = self.work or Path(_env("LODESTAR_WORK", self.chatbot / "data" / "work"))
        self.gold = self.gold or Path(_env("BENCH_GOLD", self.chatbot / "data" / "goldstandard_testing_dataset.xlsx"))
        self.gold_sheet = self.gold_sheet or _env("BENCH_GOLD_SHEET", "descriptor_updates_13052026")
        self.key_table = self.key_table or Path(_env(
            "BENCH_KEY_TABLE", self.root / "kid2-spot-osm-tag-search-api" / "datasets" / "SPOT_OSM-tag-bundles.csv"))
        if self.scorer is None:
            given = os.getenv("BENCH_SCORER_PYTHON")
            self.scorer = shlex.split(given) if given else [
                "uv", "run", "--no-project", "--python", "3.11", "--with-requirements",
                str(REPO / "benchmarking" / "requirements.txt"), "python"]
        self.oneshot_model = self.oneshot_model or _env("BENCH_ONESHOT_MODEL", "GPT-oss-120b")
        self.workers = int(_env("BENCH_WORKERS", self.workers))

    @property
    def bench_dir(self) -> Path:
        return self.work / "bench"

    @property
    def runs_dir(self) -> Path:
        return self.work / "e2e" / "runs"

    def run_dir(self, name: str) -> Path:
        return self.bench_dir / name

    @property
    def nlp_dir(self) -> Path:
        return self.root / "kid2-spot-central-nlp-api"

    @property
    def nlp_prompt(self) -> Path:
        return self.nlp_dir / "data" / "prompt.txt"


BASELINE_FILE = REPO / "baseline.json"
