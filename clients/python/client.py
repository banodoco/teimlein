"""Python client for the one Open Timeline implementation (OCD-9).

This client reimplements no editing rule. It serialises one
Section 12 batch request as strict JSON on the stdin of
``python -m open_timeline.edit batch PATH``, parses the one JSON
response on stdout, and does the same for one
``python -m open_timeline.inspect PATH --json`` query. Every
decision about identity, time, clocks, diagnostics and the
normalised result stays in the existing CLI, which is also what
the TypeScript client in ``clients/typescript`` drives, so both
languages observe identical changes, errors, clocks and results.

Callers must still check the response themselves: on an applied
batch, each result's ``changed_ids`` and, for time-changing
operations, its ``windows`` list (``{id, before, after}`` per use
whose film range changed, target and rippled uses alike, OCD-9d).
A refused batch (exit 1) is returned, not raised, with
``patch: null`` and empty ``changed_ids``.

Decisions
---------
- Subprocess CLI only. This module never imports ``open_timeline``
  editing or inspection logic, never builds OTIO objects or
  ``metadata.p`` patches, and never computes a placement, window,
  duration or clock value. Naming inspect options maps them
  verbatim onto CLI flags; combining modes or passing a non-integer
  ``at``/``limit`` is refused locally with ``ValueError`` before
  any subprocess starts, because the CLI would otherwise exit 2
  with usage text instead of one JSON diagnostic.
- Exit codes: batch exit 0 (applied) and 1 (refused) both return
  the parsed Section 12.3 response; batch exit 2 and any inspect
  failure raise :class:`ClientError` carrying the parsed
  diagnostic. Unparseable stdout also raises :class:`ClientError`.
- Strict JSON out: requests are serialised with
  ``allow_nan=False``, so a non-finite number raises ``ValueError``
  here instead of reaching the CLI. Responses are decoded with
  plain ``json``; the CLI already emits strict JSON.
- Repository root: the parent of this file's parent directory,
  overridable with ``repo_root=`` or ``OPEN_TIMELINE_REPO_ROOT``.
  The Python executable defaults to ``sys.executable`` (the
  caller's interpreter), overridable with ``python=`` or
  ``OPEN_TIMELINE_PYTHON``; the TypeScript client defaults to
  ``python3``, so point both at the same interpreter to compare
  like with like.
- Fresh process per batch and per inspect query (Section 14, v0):
  there is no retained session, so batched queries mean many
  operations in one batch request, not many requests in one
  process. See ``clients/DECISION.md`` for measured costs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

__all__ = ["ClientError", "batch", "inspect_doc"]


class ClientError(Exception):
    """The CLI failed without a usable result.

    ``diagnostic`` is the parsed Section 11 diagnostic object when
    the CLI emitted one, else ``None``; ``exit_code``, ``stdout``
    and ``stderr`` keep the raw outcome for the caller.
    """

    def __init__(self, message, *, diagnostic=None, exit_code=None,
                 stdout="", stderr=""):
        super().__init__(message)
        self.diagnostic = diagnostic
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr


def _repo_root(repo_root):
    if repo_root is not None:
        return Path(repo_root)
    env = os.environ.get("OPEN_TIMELINE_REPO_ROOT")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2]


def _python(python):
    if python is not None:
        return str(python)
    return os.environ.get("OPEN_TIMELINE_PYTHON") or sys.executable


def _env(root):
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(root) + (os.pathsep + existing if existing else "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run(argv, root, python, input_text=None):
    proc = subprocess.run(
        [python, "-m", *argv],
        cwd=str(root),
        env=_env(root),
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    return proc


def _parse(stdout, stderr, exit_code, what):
    try:
        return json.loads(stdout)
    except (ValueError, TypeError):
        raise ClientError(
            f"{what} did not emit one JSON object (exit {exit_code})",
            exit_code=exit_code, stdout=stdout, stderr=stderr) from None


def batch(document_path, request, *, repo_root=None, python=None):
    """Run one Section 12 batch against ``document_path``.

    ``request`` is the decoded JSON request object (Section 12.1),
    sent verbatim. Returns the parsed response (Section 12.3) for
    both an applied and a refused batch. An applied batch rewrites
    ``document_path``; a refused one leaves it untouched.
    """
    payload = json.dumps(request, ensure_ascii=False, allow_nan=False)
    root = _repo_root(repo_root)
    proc = _run(["open_timeline.edit", "batch", str(document_path)],
                root, _python(python), input_text=payload)
    parsed = _parse(proc.stdout, proc.stderr, proc.returncode, "batch CLI")
    if proc.returncode in (0, 1) and isinstance(parsed, dict) \
            and "status" in parsed and "results" in parsed:
        return parsed
    diagnostic = parsed if isinstance(parsed, dict) else None
    raise ClientError(
        f"batch CLI failed (exit {proc.returncode})",
        diagnostic=diagnostic, exit_code=proc.returncode,
        stdout=proc.stdout, stderr=proc.stderr)


_MODES = ("at", "outline", "uses", "select_placement", "select_name",
          "impact_placement", "impact_definition", "impact_default")


def inspect_doc(document_path, *, at=None, outline=False, uses=False,
                name=None, definition=None, placement=None, track=None,
                select_placement=None, select_name=None,
                impact_placement=None, impact_definition=None,
                impact_default=None, limit=None, repo_root=None,
                python=None):
    """Run one inspect query (``python -m open_timeline.inspect``).

    Options map verbatim onto the CLI flags of the same names.
    Returns the parsed JSON result; a diagnostic refusal raises
    :class:`ClientError` with ``.diagnostic`` set.
    """
    given = {"at": at, "outline": outline, "uses": uses,
             "select_placement": select_placement,
             "select_name": select_name,
             "impact_placement": impact_placement,
             "impact_definition": impact_definition,
             "impact_default": impact_default}
    active = [key for key in _MODES if given[key] not in (None, False)]
    if len(active) > 1:
        raise ValueError(f"choose one inspection mode, got {active}")
    for label, value in (("at", at), ("limit", limit)):
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, int)):
            raise ValueError(f"{label} must be an integer")
    argv = ["open_timeline.inspect", str(document_path), "--json"]
    if at is not None:
        argv += ["--at", str(at)]
    elif outline:
        argv += ["--outline"]
    elif uses:
        argv += ["--uses"]
        for flag, value in (("--name", name), ("--definition", definition),
                            ("--placement", placement), ("--track", track)):
            if value is not None:
                argv += [flag, str(value)]
    elif select_placement is not None:
        argv += ["--select-placement", str(select_placement)]
    elif select_name is not None:
        argv += ["--select-name", str(select_name)]
    elif impact_placement is not None:
        argv += ["--impact-placement", str(impact_placement)]
    elif impact_definition is not None:
        argv += ["--impact-definition", str(impact_definition)]
    elif impact_default is not None:
        argv += ["--impact-default", str(impact_default)]
    if limit is not None:
        argv += ["--limit", str(limit)]
    root = _repo_root(repo_root)
    proc = _run(argv, root, _python(python))
    if proc.returncode == 0:
        return _parse(proc.stdout, proc.stderr, proc.returncode,
                      "inspect CLI")
    parsed = None
    try:
        parsed = json.loads(proc.stdout)
    except (ValueError, TypeError):
        parsed = None
    raise ClientError(
        f"inspect CLI failed (exit {proc.returncode})",
        diagnostic=parsed if isinstance(parsed, dict) else None,
        exit_code=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
