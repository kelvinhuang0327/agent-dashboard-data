#!/usr/bin/env python3
"""Run the read-only Handoff Kit release checks."""

from __future__ import annotations

import argparse
import ast
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any


TEST_PATTERNS = (
    "test_handoff_*.py",
    "test_hf_*.py",
    "test_untrusted_signals.py",
    "test_report_contract_linter.py",
    "test_claims.py",
)

# Python 3.9 does not expose sys.stdlib_module_names. This fallback contains
# the import roots shipped with the Python 3.9 standard library.
_PY39_STDLIB = frozenset(
    "abc aifc antigravity argparse array ast asynchat asyncio asyncore "
    "atexit audioop base64 bdb binascii binhex bisect builtins bz2 "
    "calendar cgi cgitb chunk cmath cmd code codecs codeop collections "
    "colorsys compileall concurrent configparser contextlib contextvars "
    "copy copyreg cProfile crypt csv ctypes curses dataclasses datetime "
    "dbm decimal difflib dis distutils doctest email encodings ensurepip "
    "enum errno faulthandler fcntl filecmp fileinput fnmatch fractions "
    "ftplib functools gc getpass gettext glob graphlib grp gzip hashlib "
    "heapq hmac html http imaplib imghdr imp importlib inspect io ipaddress "
    "itertools json keyword lib2to3 linecache locale logging lzma mailbox "
    "mailcap marshal math mimetypes mmap modulefinder msilib msvcrt "
    "multiprocessing netrc nis nntplib nt ntpath nturl2path numbers "
    "operator optparse os parser pathlib pdb pickle pickletools pipes "
    "pkgutil platform plistlib poplib posix posixpath pprint profile "
    "pstats pty pwd py_compile pyclbr pydoc queue quopri random re readline "
    "reprlib resource rlcompleter runpy sched secrets select selectors "
    "shelve shutil signal site smtpd smtplib sndhdr socket socketserver "
    "spwd sqlite3 sre_compile sre_constants sre_parse ssl stat statistics "
    "string stringprep struct subprocess sunau symtable sys sysconfig "
    "tabnanny tarfile telnetlib tempfile termios textwrap this threading "
    "time timeit tkinter token tokenize trace traceback tracemalloc "
    "tty turtle turtledemo types typing unicodedata unittest urllib uu "
    "uuid venv warnings wave weakref webbrowser winreg winsound wsgiref "
    "xdrlib xml xmlrpc zipapp zipfile zipimport zlib zoneinfo"
    .split()
)


def _stdlib_names() -> frozenset[str]:
    names = getattr(sys, "stdlib_module_names", None)
    return frozenset(names) if names is not None else _PY39_STDLIB


class _DuplicateJSONKey(ValueError):
    pass


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJSONKey(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _check_schema(repo: Path) -> dict[str, Any]:
    path = repo / "schema" / "handoff-header.schema.json"
    try:
        content = path.read_bytes().decode("utf-8", errors="strict")
        parsed = json.loads(content, object_pairs_hook=_object_without_duplicate_keys)
        if not isinstance(parsed, dict):
            raise ValueError("schema JSON top level must be an object")
    except (OSError, UnicodeError, json.JSONDecodeError, _DuplicateJSONKey, ValueError) as exc:
        return {"name": "schema_valid", "status": "FAIL", "details": str(exc)}
    return {"name": "schema_valid", "status": "PASS", "details": "valid UTF-8 JSON object without duplicate keys"}


def _source_files(repo: Path) -> list[Path]:
    tools = repo / "tools"
    files = sorted(tools.glob("handoff_*.py")) if tools.is_dir() else []
    files.extend(
        repo / name
        for name in (
            "tools/untrusted_signals.py",
            "tools/report_contract_linter.py",
            "scripts/demo_handoff_kit.py",
            "scripts/check_handoff_kit_release.py",
        )
    )
    return list(dict.fromkeys(files))


def _check_stdlib(repo: Path) -> dict[str, Any]:
    files = _source_files(repo)
    if not files:
        return {"name": "stdlib_only", "status": "FAIL", "details": "no target Python files found"}

    allowed = _stdlib_names()
    bad: list[str] = []
    errors: list[str] = []
    for path in files:
        try:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
        except (OSError, UnicodeError, SyntaxError) as exc:
            errors.append(f"{path.relative_to(repo)}: {exc}")
            continue
        for node in ast.walk(tree):
            roots: list[str] = []
            if isinstance(node, ast.Import):
                roots.extend(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                roots.append(node.module.split(".", 1)[0])
            for root in roots:
                if root in allowed:
                    continue
                if root == "tools" or (repo / "tools" / f"{root}.py").is_file() or (
                    repo / "tools" / root / "__init__.py"
                ).is_file():
                    continue
                # find_spec is useful on runtimes without stdlib_module_names,
                # but only a module physically under this interpreter's stdlib
                # directory counts as standard library.
                try:
                    spec = importlib.util.find_spec(root)
                except (ImportError, ModuleNotFoundError, ValueError):
                    spec = None
                origin = getattr(spec, "origin", None) if spec else None
                stdlib_dir = Path(os.__file__).resolve().parent
                if origin and Path(origin).resolve().is_relative_to(stdlib_dir):
                    continue
                bad.append(f"{path.relative_to(repo)}: {root}")

    if errors or bad:
        details = "; ".join(errors + [f"non-standard import {entry}" for entry in bad])
        return {"name": "stdlib_only", "status": "FAIL", "details": details}
    return {
        "name": "stdlib_only",
        "status": "PASS",
        "details": f"parsed {len(files)} target Python file(s); imports use stdlib or tools.*",
    }


def _check_unit_tests(repo: Path) -> dict[str, Any]:
    tests_dir = repo / "tests"
    if not tests_dir.is_dir():
        return {"name": "unit_tests", "status": "FAIL", "tests_run": 0, "failures": 0, "errors": 1, "details": "tests directory not found"}

    matched = sorted({path for pattern in TEST_PATTERNS for path in tests_dir.glob(pattern) if path.is_file()})
    if not matched:
        return {"name": "unit_tests", "status": "FAIL", "tests_run": 0, "failures": 0, "errors": 1, "details": "no workflow-matched test files"}

    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    modules = [f"tests.{path.stem}" for path in matched]
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromNames(modules)
    expected = suite.countTestCases()
    if expected == 0:
        return {"name": "unit_tests", "status": "FAIL", "tests_run": 0, "failures": 0, "errors": 1, "details": "workflow-matched files yielded 0 tests"}

    result = unittest.TestResult()
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        suite.run(result)
    failure_count = len(result.failures)
    error_count = len(result.errors)
    status = "PASS" if result.testsRun > 0 and not failure_count and not error_count else "FAIL"
    return {
        "name": "unit_tests",
        "status": status,
        "tests_run": result.testsRun,
        "failures": failure_count,
        "errors": error_count,
        "details": f"ran {result.testsRun} test(s) from {len(matched)} workflow-matched file(s)",
    }


def _check_demo(repo: Path, skip: bool) -> dict[str, Any]:
    if skip:
        return {"name": "demo_smoke", "status": "NOT_RUN", "details": "skipped by --skip-demo"}
    path = repo / "scripts" / "demo_handoff_kit.py"
    if not path.is_file():
        return {"name": "demo_smoke", "status": "FAIL", "details": "demo script not found"}
    completed = subprocess.run(
        [sys.executable, "-B", str(path)],
        cwd=str(repo),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    passed = completed.returncode == 0 and "7/7 PASS" in completed.stdout
    return {
        "name": "demo_smoke",
        "status": "PASS" if passed else "FAIL",
        "exit_code": completed.returncode,
        "details": "exit 0 and output contains 7/7 PASS" if passed else "demo did not meet smoke criteria",
    }


def _run(repo: Path, skip_demo: bool) -> dict[str, Any]:
    checks = [
        _check_schema(repo),
        _check_stdlib(repo),
        _check_unit_tests(repo),
        _check_demo(repo, skip_demo),
    ]
    failed = any(check["status"] == "FAIL" for check in checks)
    return {
        "python_version": sys.version.split()[0],
        "overall_status": "FAIL" if failed else "PASS",
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent), help="repository root (default: this script's repository)")
    parser.add_argument("--json", action="store_true", help="emit a JSON result")
    parser.add_argument("--skip-demo", action="store_true", help="mark demo_smoke NOT_RUN")
    args = parser.parse_args(argv)
    repo = Path(args.repo).expanduser()
    try:
        repo = repo.resolve(strict=True)
    except OSError:
        parser.error(f"repository path does not exist: {repo}")
    if not repo.is_dir():
        parser.error(f"repository path is not a directory: {repo}")

    result = _run(repo, args.skip_demo)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    else:
        print(f"Handoff Kit release checks: {result['overall_status']}")
        for check in result["checks"]:
            print(f"{check['name']}: {check['status']} — {check['details']}")
    return 0 if result["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
