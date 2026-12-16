"""The deployment compose (docker-compose.yml): one service, the one API, and Elasticsearch behind it. The API reads its
settings from env/api.env (sample: env/api.env.example), and no host folder is mounted over its data (the prompt and the
tag list ship in its image). Elasticsearch gets 1 GB of heap unless SPOT_ES_HEAP says otherwise, and keeps its disk
watermarks. (The local benchmark stack's halves of these tests are in benchmark/. The demo's compose has its own tests, in
benchmark/spotbench/tests/test_demo_36a.py.) Standard library only; the last test needs `docker compose` and skips without it:
python3 -m unittest discover -s tests"""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
SAMPLE = (ROOT / "env" / "api.env.example").read_text(encoding="utf-8")


def service_block(text, name):
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", text, re.MULTILINE | re.DOTALL)
    assert match, name
    return "\n".join(line for line in match.group(1).splitlines() if not line.strip().startswith("#"))


def heap(text):
    [opts] = re.findall(r"ES_JAVA_OPTS=(.*)", text)
    sizes = re.findall(r"-Xm[sx]\$\{SPOT_ES_HEAP:-(\w+)\}|-Xm[sx](\w+)", opts)
    return {a or b for a, b in sizes}


class DeployCompose(unittest.TestCase):
    def test_the_four_old_services_are_one(self):
        names = re.findall(r"^  ([a-z_]+):$", COMPOSE.split("\nservices:\n", 1)[1].split("\nnetworks:", 1)[0], re.M)
        self.assertEqual(names, ["api", "elasticsearch"])

    def test_the_api_uses_the_prompt_of_its_image(self):
        block = service_block(COMPOSE, "api")
        self.assertNotIn("/app/data", block)
        self.assertNotIn("/root/.aws", block)
        self.assertNotIn("SEARCH_ENDPOINT", block)  # the tag search is a call in the process

    def test_elasticsearch_gets_one_gigabyte_unless_told_otherwise(self):
        self.assertEqual(heap(COMPOSE), {"1g"})
        self.assertIn("${SPOT_ES_HEAP:-1g}", COMPOSE)
        self.assertNotIn("threshold_enabled=false", COMPOSE)

    # the API reads only its own secrets file
    def test_the_api_reads_only_its_own_secrets_file(self):
        found = re.findall(r"- \./(\S+\.env)", service_block(COMPOSE, "api"))
        self.assertEqual(found, ["env/api.env"])
        self.assertNotIn("./.env", COMPOSE.replace("root `.env`", ""))
        self.assertNotIn("env_file", service_block(COMPOSE, "elasticsearch"))

    def test_the_sample_holds_every_setting_the_four_services_needed(self):
        keys = set(re.findall(r"^#? ?([A-Z_]+)=", SAMPLE, re.M))
        for name in ("SERVICE_TOKEN_SECRET", "DATABASE_PASSWORD", "SEARCH_ENGINE_PASSWORD", "LLMHUB_KEY", "LLM_API_KEY",
                     "LLM_BASE_URL", "LLM_MODEL", "SPOT_MONGO_URI", "NEXTAUTH_SECRET", "APP_SALT"):
            self.assertIn(name, keys)
        self.assertRegex(SAMPLE, r"(?m)^SERVICE_TOKEN_SECRET=$")  # empty on purpose: the API refuses to start without it
        self.assertIn("LLM_TURN_TIMEOUT=50", SAMPLE)

    def test_every_port_is_bound_to_loopback(self):
        ports = re.findall(r'^\s+- "([^"]+:\d+)"$', COMPOSE, re.M)
        self.assertEqual(len(ports), 2)
        for port in ports:
            self.assertTrue(port.startswith("127.0.0.1:"), port)

    def test_elasticsearch_runs_with_security_on(self):
        self.assertIn("xpack.security.enabled=true", COMPOSE)
        self.assertNotIn("xpack.security.enabled=false", COMPOSE)
        self.assertIn("ELASTIC_PASSWORD=${ELASTIC_PASSWORD:?", COMPOSE)

    def test_the_compose_is_valid_with_the_sample(self):
        if not shutil.which("docker"):
            self.skipTest("no docker")
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "env").mkdir()
            shutil.copy(ROOT / "docker-compose.yml", folder)
            shutil.copy(ROOT / "env" / "api.env.example", Path(folder) / "env" / "api.env")
            done = subprocess.run(["docker", "compose", "-f", "docker-compose.yml", "config", "-q"], cwd=folder,
                                  capture_output=True, text=True, env={"PATH": "/usr/bin:/usr/local/bin:/bin", "HOME": folder,
                                                                       "ELASTIC_PASSWORD": "dummy"})
        if done.returncode and ("is not a docker command" in done.stderr or "unknown shorthand flag" in done.stderr):
            self.skipTest("no docker compose")
        self.assertEqual(done.returncode, 0, done.stderr)


class Hardening(unittest.TestCase):
    """Logs rotate, memory is capped, Elasticsearch has a health check, and no browser origin is allowed."""

    NAMES = ("api", "elasticsearch")

    def test_every_service_rotates_its_logs_and_has_a_memory_limit(self):
        for name in self.NAMES:
            block = service_block(COMPOSE, name)
            self.assertIn("logging: *logging", block, name)
            self.assertRegex(block, r"mem_limit: \$\{SPOT_\w+:-\d+g\}", name)
            self.assertIn("pids_limit", block, name)
        self.assertIn('max-size: "${SPOT_LOG_MAX_SIZE:-10m}"', COMPOSE)
        self.assertIn('max-file: "${SPOT_LOG_MAX_FILE:-3}"', COMPOSE)

    def test_elasticsearch_has_a_signed_in_health_check(self):
        block = service_block(COMPOSE, "elasticsearch")
        self.assertIn("healthcheck:", block)
        self.assertIn("_cluster/health", block)

    def test_the_api_allows_no_website_origin(self):
        # the old chat's SPOT_CORS_ORIGINS is not read by the API (its callers are servers); nothing here sets an origin
        self.assertNotIn("CORS", COMPOSE)


if __name__ == "__main__":
    unittest.main()
