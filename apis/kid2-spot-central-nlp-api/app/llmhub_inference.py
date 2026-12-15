import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from adopt_generation import adopt_generation
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
import disk_limit
import log_consent
from loguru import logger
from pydantic import ValidationError
from yaml_parser import validate_and_fix_yaml

# The debug log holds every model answer. It is cut every day (and when a file would take more
# than an eighth of the limit) and kept without expiry until the log files together reach
# LOG_DISK_LIMIT (default 5% of the disk); then the oldest files go first.
# LOG_FILE empty switches the file off.
LOG_FILE = os.getenv("LOG_FILE", f"{__name__}.log")
LOG_LIMIT = disk_limit.limit_from_env()  # a junk or zero value stops the start


def log_limit_bytes(path: str = LOG_FILE) -> int:
    """The limit of the log files in bytes (a share is of the disk the log is on)."""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    return LOG_LIMIT.bytes_for(shutil.disk_usage(directory).total) or 1


def log_retention(limit_bytes: int):
    """A loguru retention: the oldest files go until the total is within the limit. The newest
    file is always kept."""

    def retention(files) -> None:
        paths = sorted((Path(f) for f in files), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in paths)
        while len(paths) > 1 and total > limit_bytes:
            oldest = paths.pop(0)
            total -= oldest.stat().st_size
            oldest.unlink(missing_ok=True)

    return retention


def log_rotation(per_file_bytes: int, per_file_seconds: float = 86400):
    """A loguru rotation: a new file after `per_file_seconds` (a day by default) and when a file
    would pass `per_file_bytes`."""
    opened = {"at": None}

    def rotate(message, file) -> bool:
        now = message.record["time"].timestamp()
        if opened["at"] is None:
            opened["at"] = now
        file.seek(0, 2)
        if now - opened["at"] >= per_file_seconds or file.tell() + len(message) > per_file_bytes:
            opened["at"] = now
            return True
        return False

    return rotate


def log_plan(limit_bytes: int) -> tuple:
    """(rotation, retention budget): a file takes at most an eighth of the limit and the retention
    keeps the older files within the rest, so the files together never pass the limit (a quarter
    for the active file on top of a full limit was up to 1.25 times)."""
    per_file = max(1, limit_bytes // 8)
    return log_rotation(per_file), max(1, limit_bytes - per_file)


if LOG_FILE:
    _rotation, _budget = log_plan(log_limit_bytes())
    logger.add(LOG_FILE, rotation=_rotation, retention=log_retention(_budget))

load_dotenv()



def hub_extra_body() -> dict | None:
    """Extra request fields for the LLM hub. With LLMHUB_NO_CACHE=1 the hub (a LiteLLM proxy) is
    asked for a fresh answer instead of the one it stored for the same request, so test runs see
    the model's run-to-run variation (and a retry does not get the same failed answer back).
    Off by default: production behaves as before."""
    if os.getenv("LLMHUB_NO_CACHE", "").strip().lower() in ("1", "true", "yes"):
        return {"cache": {"no-cache": True}}
    return None


llm = ChatOpenAI(
    model=os.getenv("LLMHUB_MODEL"),
    base_url=os.getenv("LLMHUB_ENDPOINT"),
    api_key=os.getenv("LLMHUB_KEY"),
    # the hub's own answer time (LLMHUB_TIMEOUT_SECONDS) and no hidden retries of the client (23: the
    # endpoint decides how often and how long it asks, inside REQUEST_BUDGET_SECONDS)
    timeout=float(os.getenv("LLMHUB_TIMEOUT_SECONDS", "40")),
    max_retries=0,
    max_tokens=10000,
    temperature=0,
    extra_body=hub_extra_body(),
)

APP_DIR = Path(__file__).resolve().parent
# The prompt that ships with the code: /app/data/prompt.txt in the image (app/ is copied to /app,
# data/ to /app/data), data/prompt.txt next to app/ in a checkout. The old default "prompt.txt"
# (relative to the working directory) existed in neither place.
DEFAULT_PROMPT_FILES = (APP_DIR / "data" / "prompt.txt", APP_DIR.parent / "data" / "prompt.txt")


def prompt_file() -> Path:
    """PROMPT_FILE when set, else the prompt that ships with the code."""
    configured = os.environ.get("PROMPT_FILE", "").strip()
    if configured:
        return Path(configured)
    for candidate in DEFAULT_PROMPT_FILES:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"no prompt: set PROMPT_FILE or add one of {[str(p) for p in DEFAULT_PROMPT_FILES]}")


PROMPT_FILE = prompt_file()
SYSTEM_PROMPT = PROMPT_FILE.read_text(encoding="utf-8")
PROMPT_SHA256 = hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()
# Which prompt answers is visible in the log at start, in /health and in every log record.
logger.info(f"System prompt {PROMPT_FILE} sha256 {PROMPT_SHA256}")


@dataclass
class LLMHubResponse:
    """Minimal response wrapper returned by LLMHubInference.generate()."""

    content: object
    status_code: int = 200


async def query(sentence: str, environment: str) -> LLMHubResponse:
    """
    Args:
        sentence (str): The user sentence to process.
        environment (str): Execution environment indicator (e.g., "dev", "prod").

    Returns:
        LLMHubResponse: Wrapper with model text on success (200)
            or an error string on failure (400).
    """
    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=f"SENTENCE: {sentence}\n\nOUTPUT:"),
    ]

    response = await llm.ainvoke(messages)
    return LLMHubResponse(content=response.content, status_code=200)


class LLMHubInference:
    """
    Thin wrapper around a LLM Hub generation endpoint.

    Provides:
      - request construction and dispatch
      - extraction of the structured model output
      - adaptation into the final IMR graph shape
    """

    model_id = os.getenv("LLMHUB_MODEL")
    prompt_file = PROMPT_FILE
    prompt_sha256 = PROMPT_SHA256

    async def generate(self, sentence: str, environment: str) -> LLMHubResponse:
        """
        Generate a structured IMR using the LLM endpoint.

        Args:
            sentence (str): Input sentence to process.
            environment (str): Execution environment indicator (e.g., "dev", "prod").

        Returns:
            LLMHubResponse: Wrapper with IMROutput on success or error string on failure.
        """
        return await query(sentence.lower(), environment)

    def get_raw_output(self, response: LLMHubResponse) -> str:
        """
        Extract the IMROutput from the response wrapper.

        Args:
            response (LLMHubResponse): Response wrapper returned by `generate`.

        Returns:
            str: The content string from the LLM response.
        """
        return response.content

    async def adopt(self, raw_response: str) -> dict:
        # The model's answer is made from what the user typed: logged only with the agreement.
        if log_consent.text_allowed.get():
            logger.debug(f"Raw LLMHub response: {raw_response}")
        result = validate_and_fix_yaml(raw_response)
        result = await adopt_generation(result)
        return result


if __name__ == "__main__":
    import asyncio

    async def main():
        output = await query(
            'find all bars that are called "trink" that are close to a kiosk in bonn',
            environment="dev",
        )
        print(output)

    asyncio.run(main())
