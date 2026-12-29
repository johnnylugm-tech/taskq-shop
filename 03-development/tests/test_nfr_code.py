"""[NFR-02] [NFR-03] [NFR-05] [NFR-11] Static and unit cases over the product source."""

import ast
import asyncio
import hashlib
import hmac
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from radon.complexity import cc_visit
from radon.metrics import mi_visit
from radon.raw import analyze
from test_fr01 import db  # noqa: F401  (fixture)
from test_fr06 import _string_built_sql

from taskq_api.__main__ import main
from taskq_api.config import load_settings
from taskq_api.repository.session import open_engine, open_unit_of_work
from taskq_api.service.auth import authenticate
from taskq_api.service.dbcall import run_blocking
from taskq_api.service.runner.process import run_command

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "03-development" / "src"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def sources(base=SRC):
    """(path, text, tree) of every Python file below `base`."""
    for path in sorted(base.rglob("*.py")):
        content = path.read_text(encoding="utf-8")
        yield path.relative_to(ROOT).as_posix(), content, ast.parse(content)


def nodes(kind):
    for name, _, tree in sources():
        for node in ast.walk(tree):
            if isinstance(node, kind):
                yield name, node


@pytest.mark.parametrize("violations", ["0"])
def test_nfr02_no_shell_eval_exec(violations):
    result = [f"{name}:{call.lineno}" for name, call in nodes(ast.Call)
              if (isinstance(call.func, ast.Name) and call.func.id in {"eval", "exec"})
              or any(k.arg == "shell" and not (isinstance(k.value, ast.Constant) and not k.value.value)
                     for k in call.keywords)]

    assert len(result) == int(violations), result


@pytest.mark.parametrize("violations", ["0"])
def test_nfr02_no_sql_built_by_fstring_percent_or_plus(violations):
    result = [f"{name}:{hit}" for name, _, tree in sources() for hit in _string_built_sql(tree)]

    assert len(result) == int(violations), result


@pytest.mark.parametrize("hash_length", ["64"])
def test_nfr02_api_key_hashed_and_compared_in_constant_time(db, monkeypatch, capsys, hash_length):  # noqa: F811
    assert main(["key", "create", "--scope", "read"]) == 0
    plaintext = capsys.readouterr().out.strip()
    database_file = Path(db.engine.url.database)
    compared = []
    compare_digest = hmac.compare_digest
    monkeypatch.setattr(hmac, "compare_digest",
                        lambda a, b: compared.append((a, b)) or compare_digest(a, b))

    with open_engine(load_settings()) as engine, open_unit_of_work(engine) as uow:
        key = authenticate(uow, plaintext)

    assert key.key_hash == hashlib.sha256(plaintext.encode()).hexdigest()
    assert len(key.key_hash) == int(hash_length)
    assert compared == [(key.key_hash, key.key_hash)]
    assert plaintext.encode() not in database_file.read_bytes()


@pytest.mark.parametrize("high,medium", [("0", "0")])
def test_nfr02_bandit_reports_no_high_or_medium(high, medium):
    run = subprocess.run([sys.executable, "-m", "bandit", "-q", "-r", str(SRC), "-f", "json"],
                         capture_output=True, text=True, timeout=120)
    report = json.loads(run.stdout)
    severities = [issue["issue_severity"] for issue in report["results"]]

    assert report["errors"] == []
    assert severities.count("HIGH") == int(high)
    assert severities.count("MEDIUM") == int(medium)


@pytest.mark.parametrize("violations", ["0"])
def test_nfr03_no_bare_except_or_except_exception_pass(violations):
    def swallows(handler):
        if handler.type is None:
            return True
        broad = re.search(r"\b(Base)?Exception\b", ast.unparse(handler.type))
        return bool(broad) and all(
            isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
            for s in handler.body)

    result = [f"{name}:{h.lineno}" for name, h in nodes(ast.ExceptHandler) if swallows(h)]

    assert len(result) == int(violations), result


@pytest.mark.parametrize("swallowed", ["0"])
def test_nfr03_cancelled_error_is_always_reraised(swallowed):
    caught = [f"{name}:{h.lineno}" for name, h in nodes(ast.ExceptHandler)
              if (h.type is None or re.search(r"CancelledError|BaseException", ast.unparse(h.type)))
              and not any(isinstance(n, ast.Raise) for n in ast.walk(h))]
    suppressed = [f"{name}:{c.lineno}" for name, c in nodes(ast.Call)
                  if ast.unparse(c.func).endswith("suppress")
                  and re.search(r"CancelledError|BaseException", ast.unparse(c))]

    async def cancel(work):
        task = asyncio.create_task(work)
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            return True
        return False

    async def scenario():
        return [await cancel(run_command("sleep 30", 30)),
                await cancel(run_blocking(time.sleep, 0.3))]

    assert len(caught) + len(suppressed) == int(swallowed), caught + suppressed
    assert asyncio.run(scenario()) == [True, True]


@pytest.mark.parametrize("coverage_pct,missing", [("100", "0")])
def test_nfr05_public_symbols_have_docstrings_with_requirement_refs(coverage_pct, missing):
    def public_symbols(body):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not node.name.startswith("_"):
                    yield node
                if isinstance(node, ast.ClassDef):
                    yield from public_symbols(node.body)

    symbols = [(f"{name}:{node.name}", ast.get_docstring(node) or "")
               for name, _, tree in sources() for node in public_symbols(tree.body)]
    result_missing = [name for name, doc in symbols
                      if not re.search(r"\[(FR|NFR)-\d{2}\]", doc)]

    assert symbols
    assert len(result_missing) == int(missing), result_missing
    assert 100 * (len(symbols) - len(result_missing)) / len(symbols) == int(coverage_pct)


@pytest.mark.parametrize("mi_floor", ["80"])
def test_nfr11_project_maintainability_index_at_least_80(mi_floor):
    measured = [(mi_visit(content, multi=True), analyze(content).lloc)
                for _, content, _ in sources()]
    total = sum(lloc for _, lloc in measured)
    result_mi = sum(mi * lloc for mi, lloc in measured) / total

    assert total > 0
    assert result_mi >= float(mi_floor)


@pytest.mark.parametrize("cc_max", ["10"])
def test_nfr11_function_cyclomatic_complexity_at_most_10(cc_max):
    blocks = [(name, block) for name, content, _ in sources() for block in cc_visit(content)]
    result = [f"{name}:{block.name}={block.complexity}" for name, block in blocks
              if block.complexity > int(cc_max)]

    assert blocks
    assert result == []


@pytest.mark.parametrize("max_file_lines,max_dir_files", [("400", "15")])
def test_nfr11_file_line_and_directory_file_limits(max_file_lines, max_dir_files):
    # SAD 2.1 states the limit for the tree it lists, which includes the tests.
    files = [p for p in (ROOT / "03-development").rglob("*.py") if "__pycache__" not in p.parts]
    long_files = {p.relative_to(ROOT).as_posix(): len(p.read_text(encoding="utf-8").splitlines())
                  for p in files
                  if len(p.read_text(encoding="utf-8").splitlines()) > int(max_file_lines)}
    directories = [p.parent.relative_to(ROOT).as_posix() for p in files]
    crowded = {d for d in directories if directories.count(d) > int(max_dir_files)}

    assert files
    assert crowded == set()
    assert long_files == {}


@pytest.mark.parametrize("max_handler_lines", ["40"])
def test_nfr11_api_handlers_at_most_40_lines(max_handler_lines):
    def is_route(decorator):
        return (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)
                and decorator.func.attr in HTTP_METHODS)

    handlers = {f"{name}:{node.name}": node.end_lineno - node.lineno + 1
                for name, node in nodes(ast.AsyncFunctionDef)
                if any(is_route(d) for d in node.decorator_list)}

    assert len(handlers) >= 9
    assert {n: size for n, size in handlers.items() if size > int(max_handler_lines)} == {}
