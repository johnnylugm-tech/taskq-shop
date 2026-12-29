"""[NFR-01] [NFR-09] [NFR-10] Rules about the test sources themselves, read statically."""

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "03-development" / "tests"
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def trees(base=TESTS):
    return {p.relative_to(ROOT).as_posix(): ast.parse(p.read_text(encoding="utf-8"))
            for p in sorted(base.rglob("*.py"))}


def functions(base=TESTS):
    return [(name, node) for name, tree in trees(base).items()
            for node in ast.walk(tree) if isinstance(node, FUNCTIONS)]


def imports(tree):
    """Dotted names that the module imports."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


@pytest.mark.parametrize("latency_tests,unbenchmarked", [("2", "0")])
def test_nfr01_latency_tests_measure_with_pytest_benchmark(latency_tests, unbenchmarked):
    latency = [node for _, node in functions()
               if re.match(r"test_nfr01_.*p95_under", node.name)]
    result = [node.name for node in latency
              if "benchmark" not in [a.arg for a in node.args.args]
              or "measure(" not in ast.unparse(node)]
    helpers = [ast.unparse(node) for _, node in functions() if node.name == "measure"]

    assert len(latency) == int(latency_tests)
    assert any("benchmark.pedantic(" in helper for helper in helpers)
    assert len(result) == int(unbenchmarked), result


@pytest.mark.parametrize("skip_markers", ["0"])
def test_nfr09_no_skip_skipif_xfail_in_test_sources(skip_markers):
    banned = re.compile(r"(pytest(\.mark)?|unittest)\.(skip|skipif|skipIf|xfail|importorskip)")
    result = [f"{name}:{node.lineno}" for name, tree in trees().items() for node in ast.walk(tree)
              if (isinstance(node, ast.Attribute) and banned.fullmatch(ast.unparse(node)))
              or (isinstance(node, ast.ImportFrom) and node.module == "pytest"
                  and {a.name for a in node.names} & {"skip", "xfail", "importorskip", "mark"})]

    assert len(result) == int(skip_markers), result


@pytest.mark.parametrize("zero_assert", ["0"])
def test_nfr09_every_test_function_has_an_assert(zero_assert):
    def asserts_directly(node):
        return any(isinstance(n, ast.Assert)
                   or (isinstance(n, ast.Call) and ast.unparse(n.func) == "pytest.raises")
                   for n in ast.walk(node))

    helpers = {node.name for _, node in functions()
               if not node.name.startswith("test_") and asserts_directly(node)}

    def asserts(node):
        called = {ast.unparse(n.func).split(".")[-1]
                  for n in ast.walk(node) if isinstance(n, ast.Call)}
        return asserts_directly(node) or bool(called & helpers)

    tests = [(name, node) for name, node in functions() if node.name.startswith("test_")]
    result = [f"{name}:{node.name}" for name, node in tests if not asserts(node)]

    assert tests
    assert len(result) == int(zero_assert), result


@pytest.mark.parametrize("exclusions", ["0"])
def test_nfr09_no_test_exclusion_via_ignore_deselect_or_testpaths(exclusions):
    banned = re.compile(r"--ignore|--deselect|collect_ignore|testpaths|norecursedirs"
                        r"|pytest\b[^\n]*\s-k[ =]")
    configs = [ROOT / n for n in ("pyproject.toml", "setup.cfg", "pytest.ini", "tox.ini",
                                  "Makefile", "conftest.py")]
    configs += [*ROOT.glob(".github/workflows/*.yml"), *TESTS.rglob("conftest.py")]
    result = [f"{p.name}: {m[0]}" for p in configs if p.exists()
              for m in banned.finditer(p.read_text(encoding="utf-8"))]

    assert (ROOT / "Makefile") in configs
    assert len(result) == int(exclusions), result


@pytest.mark.parametrize("in_memory_uses", ["0"])
def test_nfr09_migration_tests_use_sqlite_file_not_in_memory(in_memory_uses):
    migration = {name: tree for name, tree in trees().items()
                 if any(i.split(".")[0] in ("alembic", "migrations") for i in imports(tree))}
    result = [f"{name}:{node.lineno}" for name, tree in migration.items()
              for node in ast.walk(tree)
              if isinstance(node, ast.Constant) and isinstance(node.value, str)
              and (":memory:" in node.value or re.fullmatch(r"sqlite(\+\w+)?://", node.value))]

    assert "03-development/tests/test_fr07.py" in migration
    assert len(result) == int(in_memory_uses), result


@pytest.mark.parametrize("high_risk_modules,untested", [("4", "0")])
def test_nfr09_high_risk_modules_each_have_dedicated_tests(high_risk_modules, untested):
    modules = ("taskq_api.service.runner", "taskq_api.service.auth",
               "taskq_api.repository.session", "migrations.versions.v3_split_results")

    def covers(tree, module):
        """A test module imports it, or (for a revision) names the revision id."""
        revision = module.rsplit(".", 1)[-1]
        return any(i == module or i.startswith(f"{module}.") for i in imports(tree)) or (
            module.startswith("migrations.")
            and any(isinstance(n, ast.Constant) and n.value == revision for n in ast.walk(tree)))

    unit_tests = [tree for name, tree in trees().items() if re.search(r"/test_fr\d+\.py$", name)]
    result = [m for m in modules if not any(covers(tree, m) for tree in unit_tests)]

    assert len(modules) == int(high_risk_modules)
    assert len(result) == int(untested), result


@pytest.mark.parametrize("direct_handler_calls", ["0"])
def test_nfr10_integration_tests_drive_app_via_asgitransport(direct_handler_calls):
    integration = trees(TESTS / "integration")
    result = [f"{name}: {module}" for name, tree in integration.items()
              for module in imports(tree) if module.startswith("taskq_api.api")]
    drivers = [name for name, tree in integration.items()
               if any(isinstance(n, ast.Attribute) and ast.unparse(n) == "httpx.ASGITransport"
                      for n in ast.walk(tree))]

    assert integration and drivers
    assert len(result) == int(direct_handler_calls), result


@pytest.mark.parametrize("error_codes,missing_scenarios", [("7", "0")])
def test_nfr10_integration_suite_covers_required_scenarios(error_codes, missing_scenarios):
    tests = [(node.name, node) for _, node in functions(TESTS / "integration")
             if node.name.startswith("test_")]
    codes = (401, 403, 404, 409, 422, 429, 503)
    asserted = set()
    for _, test in tests:
        for node in ast.walk(test):
            checks = isinstance(node, ast.Assert) or (
                isinstance(node, ast.Call) and ast.unparse(node.func) == "assert_problem")
            if checks:
                asserted.update(n.value for n in ast.walk(node) if isinstance(n, ast.Constant))
    scenarios = {"crud": r"lifecycle_from_creation_to_deletion", "migration": r"migration_round_trip",
                 "rate limit": r"rate_limit_triggers_and_recovers", "drain": r"drains"}
    missing = [code for code in codes if code not in asserted]
    missing += [label for label, pattern in scenarios.items()
                if not any(re.search(pattern, name) for name, _ in tests)]

    assert len(codes) == int(error_codes)
    assert len(missing) == int(missing_scenarios), missing
