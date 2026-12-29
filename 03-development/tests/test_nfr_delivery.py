"""[NFR-06] [NFR-07] [NFR-08] [NFR-12] Cases over the delivered configuration files."""

import configparser
import json
import os
import re
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "03-development" / "src" / "taskq_api"
LINT_IMPORTS = str(Path(sys.executable).with_name("lint-imports"))
ALLOWED = {"MIT", "MIT-0", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "PSF", "PSF-2.0"}
# Trove classifier names that pip-licenses prints next to, or instead of, the SPDX id.
CLASSIFIERS = {"MIT License", "BSD License", "BSD 3-Clause License", "Apache Software License"}
TASKQ_VARIABLES = {f"TASKQ_{name}" for name in (
    "DB_URL", "DB_POOL_SIZE", "TASK_TIMEOUT", "MAX_CONCURRENT", "DRAIN_TIMEOUT", "RATE_BURST",
    "RATE_PER_SEC", "CORS_ORIGINS", "LOG_LEVEL", "LOG_FORMAT", "HOST", "PORT")}


def contracts():
    """Contract sections of .importlinter by name."""
    parser = configparser.ConfigParser()
    assert parser.read(ROOT / ".importlinter", encoding="utf-8")
    return {s.split(":")[-1]: parser[s] for s in parser.sections() if ":contract:" in s}


def of_type(kind):
    return [c for c in contracts().values() if c["type"] == kind]


def lines(value):
    return [line.strip() for line in value.splitlines() if line.strip()]


def requirement_lines(name):
    content = (ROOT / name).read_text(encoding="utf-8").splitlines()
    return [line.split("#")[0].strip() for line in content
            if line.split("#")[0].strip() and not line.startswith("-")]


def pins(name):
    return {canonicalize_name(r.name): str(r.specifier).removeprefix("==")
            for r in map(Requirement, requirement_lines(name))}


def runtime_tree():
    """Installed direct and transitive dependencies of requirements.txt, with versions."""
    pending = list(map(Requirement, requirement_lines("requirements.txt")))
    found, seen = {}, set()
    while pending:
        requirement = pending.pop()
        name = canonicalize_name(requirement.name)
        for extra in {"", *requirement.extras}:
            if (name, extra) in seen:
                continue
            seen.add((name, extra))
            found[name] = metadata.version(name)
            for child in map(Requirement, metadata.requires(name) or []):
                if child.marker is None or child.marker.evaluate({"extra": extra}):
                    pending.append(child)
    return found


def sbom():
    return json.loads((ROOT / "08-config" / "SBOM.json").read_text(encoding="utf-8"))[
        "dependencies"]


@pytest.mark.parametrize("layers,independence_modules", [("4", "2")])
def test_nfr06_importlinter_declares_layers_and_independence_contracts(
        layers, independence_modules):
    (layered,), (independent,) = of_type("layers"), of_type("independence")

    assert lines(layered["layers"]) == [
        f"taskq_api.{n}" for n in ("api", "service", "repository", "models")]
    assert len(lines(layered["layers"])) == int(layers)
    assert sorted(lines(independent["modules"])) == ["taskq_api.config", "taskq_api.errors"]
    assert len(lines(independent["modules"])) == int(independence_modules)


@pytest.mark.parametrize("forbidden_contracts", ["1"])
def test_nfr06_importlinter_forbids_sqlalchemy_outside_repository(forbidden_contracts):
    found = of_type("forbidden")
    modules = {f"taskq_api.{p.stem}" for p in PACKAGE.iterdir()
               if (p.suffix == ".py" or (p / "__init__.py").exists())
               and p.stem not in {"__init__", "repository"}}

    assert len(found) == int(forbidden_contracts)
    assert lines(found[0]["forbidden_modules"]) == ["sqlalchemy"]
    assert set(lines(found[0]["source_modules"])) == modules


def lint(directory, **env):
    return subprocess.run([LINT_IMPORTS, "--no-cache"], cwd=directory, capture_output=True,
                          text=True, timeout=120, env={**os.environ, **env})


@pytest.mark.parametrize("exit_code", ["0"])
def test_nfr06_lint_imports_exits_zero(exit_code):
    run = lint(ROOT)

    assert run.returncode == int(exit_code), run.stdout + run.stderr


@pytest.mark.parametrize("planted_imports,min_exit_code", [("2", "1")])
def test_nfr06_lint_imports_rejects_sqlalchemy_import_in_service_or_api(
        tmp_path, planted_imports, min_exit_code):
    targets = ["service/auth.py", "api/tasks.py"]
    assert len(targets) == int(planted_imports)
    for index, target in enumerate(targets):
        copy = tmp_path / str(index)
        shutil.copytree(PACKAGE, copy / "taskq_api")
        shutil.copy(ROOT / ".importlinter", copy)
        with (copy / "taskq_api" / target).open("a", encoding="utf-8") as source:
            source.write("\nimport sqlalchemy  # planted\n")

        run = lint(copy, PYTHONPATH=str(copy))

        assert run.returncode >= int(min_exit_code), run.stdout
        module = "taskq_api." + target.removesuffix(".py").replace("/", ".")
        assert f"{module} -> sqlalchemy" in run.stdout


@pytest.mark.parametrize("wildcard_ignores", ["0"])
def test_nfr06_importlinter_has_no_wildcard_ignore_or_downgraded_contract(wildcard_ignores):
    declared = contracts()
    result = [line for c in declared.values()
              for line in lines(c.get("ignore_imports", "")) if "*" in line]

    assert len(result) == int(wildcard_ignores)
    assert {name: c["type"] for name, c in declared.items()} == {
        "layered_architecture": "layers", "config_errors_independent": "independence",
        "sqlalchemy_only_in_repository": "forbidden"}


@pytest.mark.parametrize("overrides", ["0"])
def test_nfr06_crg_cohesion_healthy_left_at_default(overrides):
    config = json.loads((ROOT / ".methodology" / "harness_config.json").read_text("utf-8"))
    result = [key for key in ("crg_cohesion_healthy", "crg_excludes") if key in config]

    assert len(result) == int(overrides), result


@pytest.mark.parametrize("unpinned,missing_from_lock", [("0", "0")])
def test_nfr07_requirements_pinned_and_lock_covers_transitive(unpinned, missing_from_lock):
    loose = [line for name in ("requirements.txt", "requirements.lock")
             for line in requirement_lines(name)
             if not re.fullmatch(r"==[^,*]+", str(Requirement(line).specifier))]
    locked = pins("requirements.lock")
    missing = {n: v for n, v in runtime_tree().items() if locked.get(n) != v}

    assert len(loose) == int(unpinned), loose
    assert len(missing) == int(missing_from_lock), missing


@pytest.mark.parametrize("disallowed", ["0"])
def test_nfr07_every_dependency_license_is_in_allowlist(disallowed):
    licences = {canonicalize_name(e["name"]): e["license"] for e in sbom()}
    result = {name: licences.get(name) for name in pins("requirements.lock")
              if licences.get(name) not in ALLOWED}

    assert len(result) == int(disallowed), result


@pytest.mark.parametrize("disallowed", ["0"])
def test_nfr07_runtime_dependency_licenses(disallowed):
    run = subprocess.run(
        [sys.executable, "-m", "piplicenses", "--format=json", "--with-system", "--from=mixed"],
        capture_output=True, text=True, timeout=120, check=True)
    reported = {canonicalize_name(e["Name"]): e["License"] for e in json.loads(run.stdout)}
    tree = runtime_tree()
    result = {}
    for name in tree:
        parts = {part.strip() for part in reported[name].split(";")}
        # An SPDX id or a classifier must name a licence of the list, and nothing else.
        if not parts <= ALLOWED | CLASSIFIERS:
            result[name] = reported[name]

    assert tree
    assert len(result) == int(disallowed), result


@pytest.mark.parametrize("required_fields,incomplete_entries", [("4", "0")])
def test_nfr07_sbom_lists_name_version_license_and_relation(required_fields, incomplete_entries):
    fields = ("name", "version", "license", "relation")
    entries = sbom()
    incomplete = [e for e in entries if not all(e.get(f) for f in fields)
                  or e["relation"] not in ("direct", "transitive")]

    assert len(fields) == int(required_fields)
    assert len(incomplete) == int(incomplete_entries), incomplete
    assert {canonicalize_name(e["name"]): e["version"] for e in entries} == pins(
        "requirements.lock")
    assert {canonicalize_name(e["name"]) for e in entries
            if e["relation"] == "direct"} == set(pins("requirements.txt"))


@pytest.mark.parametrize("required_tools,missing", [("5", "0")])
def test_nfr07_requirements_dev_declares_required_tools(required_tools, missing):
    tools = {"import-linter", "pip-licenses", "mutmut", "pytest-benchmark", "httpx"}
    result = tools - set(pins("requirements-dev.txt"))

    assert len(tools) == int(required_tools)
    assert len(result) == int(missing), result


@pytest.mark.parametrize("enabled_flags", ["1"])
def test_nfr08_harness_config_enables_mutation_testing(enabled_flags):
    config = json.loads((ROOT / ".methodology" / "harness_config.json").read_text("utf-8"))
    enabled = [config.get("features", {}).get("mutation_testing") is True]

    assert sum(enabled) == int(enabled_flags)


@pytest.mark.parametrize("scoped_layers", ["2"])
def test_nfr08_mutation_scope_limited_to_service_and_repository_with_reason(scoped_layers):
    setup = configparser.ConfigParser()
    assert setup.read(ROOT / "setup.cfg", encoding="utf-8")
    scope = [p.strip() for p in setup["mutmut"]["paths_to_mutate"].split(",")]
    config = (ROOT / ".methodology" / "harness_config.json").read_text(encoding="utf-8")

    # The reason (run-time budget) must be written down where AC-N8.3 puts it.
    assert "service" in config and "repository" in config, "no scope note in harness_config.json"
    assert re.search(r"執行時間|run[- ]?time|execution time|time budget", config, re.IGNORECASE)
    # The SAB's repository layer also holds migrations, so a layer can span several paths.
    layers = {"03-development/src/taskq_api/service": "service",
              "03-development/src/taskq_api/repository": "repository",
              "03-development/src/migrations/env.py": "repository",
              "03-development/src/migrations/versions": "repository"}
    assert sorted(scope) == sorted(layers), scope
    assert len({layers[p] for p in scope}) == int(scoped_layers)


@pytest.mark.parametrize("required_steps,ignored_failures", [("4", "0")])
def test_nfr12_makefile_verify_system_chains_required_steps(required_steps, ignored_failures):
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    recipe = re.search(r"^verify-system:(?! export).*\n((?:\t.*\n)+)", makefile, re.MULTILINE)[1]
    steps = [
        [r"alembic upgrade head"],
        [r"pytest 03-development/tests\b"],
        [r"\$\(MAKE\) -s run", r"curl -f.*/healthz", r"curl -f.*/readyz"],
        [r"alembic downgrade base", r"alembic upgrade head"],
    ]
    position = 0
    for pattern in [p for step in steps for p in step]:
        match = re.compile(pattern).search(recipe, position)
        assert match, pattern
        position = match.end()
    ignored = re.findall(r"^\t@?-|\|\|\s*(?:true|:)|set \+e", recipe, re.MULTILINE)

    assert len(steps) == int(required_steps)
    assert "set -eu" in recipe
    assert len(ignored) == int(ignored_failures), ignored


@pytest.mark.parametrize("taskq_variables,uncommented", [("12", "0")])
def test_nfr12_env_example_declares_twelve_commented_taskq_variables(
        taskq_variables, uncommented):
    content = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    declared = [(i, line.split("=")[0]) for i, line in enumerate(content)
                if line.startswith("TASKQ_")]
    bare = [name for i, name in declared if not (i and content[i - 1].startswith("#"))]

    assert len(declared) == int(taskq_variables)
    assert {name for _, name in declared} == TASKQ_VARIABLES
    assert len(bare) == int(uncommented), bare
