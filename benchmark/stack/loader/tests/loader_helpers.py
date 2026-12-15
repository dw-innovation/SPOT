"""Helpers for the loader's tests (conftest.py holds the fixture): a throw-away database per test module, and the loader run on it.

    LOADER_TEST_DB      libpq URL of a PostGIS server's `postgres` database (the stack's:
                        postgresql://postgres:lodestar@127.0.0.1:55433/postgres); the tests create
                        `spot_loader_test_<random>` databases there and drop them (unset: skipped)
    LOADER_TEST_IMAGE   the loader's image (default spot-lodestar-loader, built by `e2e/stack.sh build`
                        or here when it is missing); the tests mount this folder over /loader, so they
                        always run the files as they are now

The image runs on the host network, so the server must be reachable from the host.
"""
from __future__ import annotations

import os
import subprocess
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlparse

import pytest

LOADER = Path(__file__).resolve().parents[1]
DATA = Path(__file__).resolve().parent / "data"
TEST_DB = os.environ.get("LOADER_TEST_DB")
IMAGE = os.environ.get("LOADER_TEST_IMAGE", "spot-lodestar-loader")

needs_db = pytest.mark.skipif(not TEST_DB, reason="LOADER_TEST_DB is not set")


def server() -> dict:
    u = urlparse(TEST_DB or "")
    return {"host": u.hostname or "127.0.0.1", "port": str(u.port or 5432),
            "user": unquote(u.username or "postgres"), "password": unquote(u.password or "")}


def db_url(name: str) -> str:
    s = server()
    return f"postgresql://{s['user']}:{s['password']}@{s['host']}:{s['port']}/{name}"


def connect(name: str):
    import psycopg2
    conn = psycopg2.connect(db_url(name), connect_timeout=10)
    conn.autocommit = True
    return conn


def query(name: str, text: str, params=None) -> list[tuple]:
    conn = connect(name)
    try:
        with conn.cursor() as cur:
            cur.execute(text, params)
            return cur.fetchall() if cur.description else []
    finally:
        conn.close()


def new_database(prefix: str = "spot_loader_test") -> str:
    name = f"{prefix}_{uuid.uuid4().hex[:8]}"
    query("postgres", f'CREATE DATABASE "{name}"')
    return name


def drop_database(name: str) -> None:
    query("postgres", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def ensure_image() -> str:
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode != 0:
        subprocess.run(["docker", "build", "--network", "host", "-q", "-t", IMAGE, str(LOADER)], check=True,
                       capture_output=True, timeout=900)
    return IMAGE


def run_loader(name: str, args: list[str], data: Path = DATA, env: dict | None = None,
               check: bool = True) -> subprocess.CompletedProcess:
    """The loader's image on database `name`, this folder mounted over /loader, `data` at /osm."""
    s = server()
    cmd = ["docker", "run", "--rm", "--network", "host", "-v", f"{LOADER}:/loader:ro", "-v", f"{data}:/osm:ro"]
    for key, value in {"PGHOST": s["host"], "PGPORT": s["port"], "PGUSER": s["user"], "PGPASSWORD": s["password"],
                       "PGDATABASE": name, **(env or {})}.items():
        cmd += ["-e", f"{key}={value}"]
    done = subprocess.run(cmd + [ensure_image(), *args], capture_output=True, text=True, timeout=600)
    if check and done.returncode != 0:
        raise AssertionError(f"loader failed ({done.returncode}): {(done.stdout + done.stderr)[-1500:]}")
    return done


def osm_objects(path: Path) -> dict[str, dict]:
    """'node/1' -> {'tags': {...}, ...} for every object of an .osm file."""
    out = {}
    for el in ET.parse(path).getroot():
        if el.tag in ("node", "way", "relation"):
            out[f"{el.tag}/{el.get('id')}"] = {"tags": {t.get("k"): t.get("v") for t in el.findall("tag")}}
    return out
