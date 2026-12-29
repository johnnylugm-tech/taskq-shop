"""Helpers of test_fr06.py."""

import ast
import re



SESSION_NAMES = {"Session", "sessionmaker", "scoped_session", "AsyncSession", "_session"}
SQL_TEXT = re.compile(
    r"\bSELECT\b.*\bFROM\b|\bINSERT\s+INTO\b|\bUPDATE\b.*\bSET\b|\bDELETE\s+FROM\b"
    r"|\bWHERE\b|\bORDER\s+BY\b|\b(CREATE|ALTER|DROP)\s+(TABLE|INDEX)\b",
    re.IGNORECASE | re.DOTALL)


def _session_references(tree):
    """Imports of sqlalchemy, and any use of a session by name, attribute or annotation."""
    found = []
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or "", *(alias.name for alias in node.names)]
        elif isinstance(node, ast.Name):
            names = [node.id]
        elif isinstance(node, ast.Attribute):
            names = [node.attr]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            names = [node.value]  # a quoted annotation such as "Session"
        found += [f"{node.lineno}: {name}" for name in names
                  if name in SESSION_NAMES or re.match(r"sqlalchemy(\.|$)", name)]
    return found


def _is_built_string(node):
    """True for an f-string with values, `+`, `%`, `.format()` and `.join()`."""
    if isinstance(node, ast.JoinedStr):
        return any(isinstance(part, ast.FormattedValue) for part in node.values)
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, (ast.Add, ast.Mod))
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"format", "join"})


def _is_raw_sql_call(node):
    """True for text(...) and exec_driver_sql(...), which take SQL as a string."""
    if not isinstance(node, ast.Call):
        return False
    called = node.func
    name = called.attr if isinstance(called, ast.Attribute) else getattr(called, "id", "")
    return name in {"text", "exec_driver_sql"}


def _imports_sqlalchemy(tree):
    return any(name.split(".")[0] == "sqlalchemy" for node in ast.walk(tree)
               for name in ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                            else [node.module or ""] if isinstance(node, ast.ImportFrom) else []))


def _string_built_sql(tree):
    """SQL text assembled from parts, and raw SQL calls whose SQL is not a plain literal.

    Only a module that imports sqlalchemy can make raw SQL calls; elsewhere `text` is a
    name like any other.
    """
    found = []
    has_sqlalchemy = _imports_sqlalchemy(tree)
    for node in ast.walk(tree):
        if _is_built_string(node):
            literal = " ".join(part.value for part in ast.walk(node)
                               if isinstance(part, ast.Constant) and isinstance(part.value, str))
            if SQL_TEXT.search(literal):
                found.append(f"{node.lineno}: built SQL")
        if has_sqlalchemy and _is_raw_sql_call(node):
            sql = node.args[0] if node.args else None
            if not (isinstance(sql, ast.Constant) and isinstance(sql.value, str)):
                found.append(f"{node.lineno}: raw SQL that is not a literal")
    return found
