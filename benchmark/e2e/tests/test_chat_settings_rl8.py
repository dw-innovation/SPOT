"""The local stack's chat takes the model settings LLM_REASONING_EFFORT and LLM_TEMPERATURE
from the shell that starts it (`LLM_REASONING_EFFORT=low ./bench stack up`), so the conversation suite can
measure a setting; unset, they are empty and the chat sends neither (the hub's defaults)."""

import unittest
from pathlib import Path

from e2e.tests.test_deploy_compose import service_block

ROOT = Path(__file__).resolve().parents[2]


class ChatSettings(unittest.TestCase):
    def setUp(self):
        self.block = service_block((ROOT / "e2e" / "compose.lodestar.yml").read_text(encoding="utf-8"), "chat")

    def test_the_chat_takes_the_reasoning_effort_and_temperature_from_the_shell(self):
        self.assertIn("LLM_REASONING_EFFORT: ${LLM_REASONING_EFFORT:-}", self.block)
        self.assertIn("LLM_TEMPERATURE: ${LLM_TEMPERATURE:-}", self.block)

    def test_the_model_itself_still_comes_from_the_chat_env_only(self):
        self.assertIn("LLM_MODEL: ${LLM_MODEL:?", self.block)


if __name__ == "__main__":
    unittest.main()
