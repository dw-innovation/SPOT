"""The deployment compose (docker-compose.yml). INF6: no host folder over the NLP's /app/data (the
prompt ships in its image). TS18: Elasticsearch gets 1 GB of heap unless SPOT_ES_HEAP says otherwise,
and keeps its disk watermarks. (The local benchmark stack's halves of these tests moved with the
end-to-end benchmark to kid2-spot-benchmark.) Standard library only:
python3 -m unittest discover -s tests"""

import re
import unittest
from pathlib import Path

COMPOSE = (Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text(encoding="utf-8")


def service_block(text, name):
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", text, re.MULTILINE | re.DOTALL)
    assert match, name
    return "\n".join(line for line in match.group(1).splitlines() if not line.strip().startswith("#"))


def heap(text):
    [opts] = re.findall(r"ES_JAVA_OPTS=(.*)", text)
    sizes = re.findall(r"-Xm[sx]\$\{SPOT_ES_HEAP:-(\w+)\}|-Xm[sx](\w+)", opts)
    return {a or b for a, b in sizes}


class DeployCompose(unittest.TestCase):
    def test_the_nlp_uses_the_prompt_of_its_image(self):
        block = service_block(COMPOSE, "central_nlp")
        self.assertNotIn("/app/data", block)
        self.assertNotIn("/root/.aws", block)

    def test_elasticsearch_gets_one_gigabyte_unless_told_otherwise(self):
        self.assertEqual(heap(COMPOSE), {"1g"})
        self.assertIn("${SPOT_ES_HEAP:-1g}", COMPOSE)
        self.assertNotIn("threshold_enabled=false", COMPOSE)

    # Session 19 (INF22, QA5/INF9, INF8)
    def test_each_service_reads_only_its_own_secrets_file(self):
        files = {}
        for name in ("osmquery", "central_nlp", "chat_api", "osmtagsearch"):
            found = re.findall(r"- \./(\S+\.env)", service_block(COMPOSE, name))
            self.assertEqual(found, [f"env/{name}.env"], name)
            files[name] = found[0]
        self.assertEqual(len(set(files.values())), 4)
        self.assertNotIn("./.env", COMPOSE.replace("root `.env`", ""))
        self.assertNotIn("env_file", service_block(COMPOSE, "elasticsearch"))

    def test_the_samples_hold_each_services_secrets_only(self):
        samples = {n: (Path(__file__).resolve().parents[1] / "env" / f"{n}.env.example").read_text(encoding="utf-8")
                   for n in ("osmquery", "central_nlp", "chat_api", "osmtagsearch")}
        for name, text in samples.items():
            self.assertIn("SERVICE_TOKEN_SECRET", text, name)
        self.assertIn("DATABASE_PASSWORD", samples["osmquery"])
        self.assertIn("LLMHUB_KEY", samples["central_nlp"])
        self.assertIn("LLM_API_KEY", samples["chat_api"])
        for name in ("osmtagsearch", "osmquery", "chat_api"):
            self.assertNotIn("LLMHUB_KEY", samples[name])
        for name in ("osmtagsearch", "osmquery", "central_nlp"):
            self.assertNotIn("LLM_API_KEY", samples[name])
        for name in ("osmtagsearch", "central_nlp", "chat_api"):
            self.assertNotIn("DATABASE_PASSWORD", samples[name])

    def test_every_port_is_bound_to_loopback(self):
        ports = re.findall(r'^\s+- "([^"]+:\d+)"$', COMPOSE, re.M)
        self.assertEqual(len(ports), 5)
        for port in ports:
            self.assertTrue(port.startswith("127.0.0.1:"), port)

    def test_elasticsearch_runs_with_security_on(self):
        self.assertIn("xpack.security.enabled=true", COMPOSE)
        self.assertNotIn("xpack.security.enabled=false", COMPOSE)
        self.assertIn("ELASTIC_PASSWORD=${ELASTIC_PASSWORD:?", COMPOSE)


if __name__ == "__main__":
    unittest.main()


class Session20Hardening(unittest.TestCase):
    """INF21, INF23, INF28 and RM hand.13: logs rotate, memory is capped, Elasticsearch has a
    health check, and the chat API's CORS origins are not '*' by default."""

    NAMES = ("osmquery", "central_nlp", "chat_api", "osmtagsearch", "elasticsearch")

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

    def test_the_chat_cors_default_is_not_any_website(self):
        self.assertNotIn('SPOT_CORS_ORIGINS:-*', COMPOSE)
        self.assertIn('SPOT_CORS_ORIGINS: "${SPOT_CORS_ORIGINS:-}"', COMPOSE)

    def test_the_chat_turn_timeout_is_in_its_sample(self):
        sample = (Path(__file__).resolve().parents[1] / "env" / "chat_api.env.example").read_text(encoding="utf-8")
        self.assertIn("LLM_TURN_TIMEOUT=50", sample)
