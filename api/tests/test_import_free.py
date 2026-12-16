"""Nothing loads, connects or raises when the package is imported, with an empty environment."""
import os
import subprocess
import sys
from pathlib import Path

API = Path(__file__).resolve().parents[1]


def run(code: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SPOT_", "SERVICE_", "MONGO", "LLM", "DATABASE"))}
    return subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(API)!r})\n" + code], env=env, capture_output=True, text=True, cwd="/")


def test_main_imports_with_nothing_set():
    p = run("import spot_api.main as m; print(type(m.app).__name__)")
    assert p.returncode == 0, p.stderr
    assert p.stdout.strip() == "FastAPI"


def test_import_loads_no_model_client_or_settings():
    p = run("""
import sys
import spot_api.main
from spot_api.common import config
heavy = [m for m in ('torch', 'sentence_transformers', 'elasticsearch', 'psycopg', 'psycopg2', 'openai', 'docarray',
                     'langchain_openai', 'pymongo') if m in sys.modules]
print('heavy', heavy)
print('settings', config._settings)
""")
    assert p.returncode == 0, p.stderr
    assert "heavy []" in p.stdout and "settings None" in p.stdout


def test_import_opens_no_socket():
    p = run("""
import socket
def refuse(*a, **k): raise AssertionError('a socket was used at import')
socket.socket.connect = refuse
socket.getaddrinfo = refuse
import spot_api.main
print('ok')
""")
    assert p.returncode == 0, p.stderr
