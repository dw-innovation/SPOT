"""The layout that runs an old service's tests against the API."""
import json
import subprocess
import sys

from legacy import run, services


def test_the_four_services_are_listed_with_the_workflows_arguments():
    assert set(services.SERVICES) == {"tagsearch", "query", "nlp", "chat"}
    for name, spec in services.SERVICES.items():
        assert (run.ROOT / spec.folder).is_dir() and spec.folder == f"api/tests/legacy/{name}"
        assert (run.ROOT / spec.folder / "pytest.ini").is_file()   # each suite is its own pytest root, so the API's conftest does not apply
    assert services.SERVICES["query"].pytest_args == ("-q", "tests")


def test_the_command_runs_in_the_suites_folder_with_its_aliases(monkeypatch):
    spec = services.SERVICES["nlp"]
    monkeypatch.setitem(services.SERVICES, "nlp", services.Legacy(spec.folder, spec.pytest_args, spec.python,
                                                                  {"health": "spot_api.common.health"}))
    cmd, env, cwd = run.command("nlp", [])
    assert cmd[-3:] == ["-p", "legacy_shim", "-q"] or cmd[-4:] == ["-p", "legacy_shim", "-q", "tests"]
    assert cwd == run.ROOT / spec.folder
    assert json.loads(env["SPOT_LEGACY_ALIASES"]) == {"health": "spot_api.common.health"}
    assert str(run.API) in env["PYTHONPATH"]
    assert run.command("nlp", ["-k", "x"])[0][-2:] == ["-k", "x"]


def test_an_old_suite_imports_the_apis_module_under_the_old_name(tmp_path):
    (tmp_path / "test_old.py").write_text(
        "import service_auth\nfrom service_auth import mint\n"
        "def test_it():\n    assert service_auth.__name__ == 'spot_api.common.service_auth'\n"
        "    assert mint('0123456789abcdef', 'x').count('.') == 2\n")
    env = {"PYTHONPATH": f"{run.API}:{run.HERE}", "SPOT_LEGACY_ALIASES": json.dumps({"service_auth": "spot_api.common.service_auth"}),
           "PATH": "/usr/bin:/bin"}
    p = subprocess.run([sys.executable, "-m", "pytest", "-p", "legacy_shim", "-q", "-p", "no:cacheprovider", str(tmp_path)],
                       env=env, cwd=tmp_path, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr


def test_the_list_and_an_unknown_name(capsys):
    assert run.main(["--list"]) == 0
    assert "tagsearch" in capsys.readouterr().out
    assert run.main(["nothing"]) == 2
