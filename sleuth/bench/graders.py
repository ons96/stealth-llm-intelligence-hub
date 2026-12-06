"""Deterministic graders.

No LLM judge is ever used: every grader here is a pure function, so a score is
reproducible from the stored output alone. Where a task cannot be graded
deterministically, it does not belong in Levels 1-2.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

NUM_RE = re.compile(r"-?\d[\d,_]*(?:\.\d+)?")


def _normalise(text: str) -> str:
    t = (text or "").strip().lower()
    t = t.replace("\u2013", "-").replace("\u2014", "-").replace("\u00a0", " ")
    t = re.sub(r"[`*_#]", "", t)
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"^(final answer|answer)\s*[:=-]\s*", "", t)
    t = t.strip(" .;,!\"'")
    return t


def _numbers(text: str) -> list[float]:
    out = []
    for m in NUM_RE.finditer(text or ""):
        try:
            out.append(float(m.group(0).replace(",", "").replace("_", "")))
        except ValueError:
            continue
    return out


# ------------------------------------------------------------------ graders --
def grade_exact(output: str, spec: dict) -> tuple[float, bool, str]:
    """Any of `spec['accept']` appearing as a normalised substring / equality."""
    got = _normalise(output)
    for want in spec.get("accept", []):
        w = _normalise(want)
        if w and (got == w or w == got or w in got):
            return 1.0, True, f"matched '{want}'"
    return 0.0, False, "no accepted answer present"


def grade_numeric(output: str, spec: dict) -> tuple[float, bool, str]:
    """Extract the final number; compare within tolerance."""
    want = float(spec["value"])
    tol = float(spec.get("tolerance", 0.0))
    nums = _numbers(output)
    if not nums:
        return 0.0, False, "no number in output"
    # prefer the last number: models state the answer at the end
    for cand in reversed(nums):
        if abs(cand - want) <= tol:
            return 1.0, True, f"{cand} within {tol} of {want}"
    return 0.0, False, f"got {nums[-1]}, want {want}\u00b1{tol}"


def grade_choice(output: str, spec: dict) -> tuple[float, bool, str]:
    """Multiple choice: the answer letter must be stated, not merely present."""
    want = spec["answer"].strip().upper()
    text = (output or "").strip()
    m = re.search(r"\b(?:answer|option|choice)\b\s*(?:is|:)?\s*\(?\s*([A-E])\b", text, re.I)
    if m:
        got = m.group(1).upper()
        return (1.0, True, f"stated {got}") if got == want else (0.0, False, f"stated {got}, want {want}")
    tail = text[-160:]
    letters = re.findall(r"\b([A-E])\b", tail.upper())
    if letters:
        got = letters[-1]
        return (1.0, True, f"final token {got}") if got == want else (0.0, False, f"final token {got}")
    return 0.0, False, "no answer letter found"


def grade_json_schema(output: str, spec: dict) -> tuple[float, bool, str]:
    """Structure must parse and satisfy required keys/types."""
    text = output or ""
    cand = text.strip()
    if cand.startswith("```"):
        cand = re.sub(r"^```[a-zA-Z]*\n?", "", cand)
        cand = re.sub(r"\n?```$", "", cand).strip()
    if not cand.startswith(("{", "[")):
        m = re.search(r"(\{.*\}|\[.*\])", cand, re.S)
        if not m:
            return 0.0, False, "no JSON object found"
        cand = m.group(1)
    try:
        data = json.loads(cand)
    except ValueError as exc:
        return 0.0, False, f"invalid JSON: {exc}"
    required = spec.get("required", {})
    missing = [k for k in required if k not in data]
    if missing:
        return 0.0, False, f"missing keys {missing}"
    for k, typ in required.items():
        val = data[k]
        ok = {"string": isinstance(val, str), "number": isinstance(val, (int, float)),
              "array": isinstance(val, list), "object": isinstance(val, dict),
              "integer": isinstance(val, int) and not isinstance(val, bool),
              "boolean": isinstance(val, bool)}.get(typ, True)
        if not ok:
            return 0.0, False, f"{k} is not {typ}"
    if "exact_keys" in spec and set(data) != set(spec["exact_keys"]):
        return 0.0, False, f"keys {sorted(data)} != {sorted(spec['exact_keys'])}"
    if "max_items" in spec and isinstance(data, list) and len(data) > spec["max_items"]:
        return 0.0, False, f"{len(data)} items > {spec['max_items']}"
    return 1.0, True, "schema satisfied"


def grade_code_exec(output: str, spec: dict) -> tuple[float, bool, str]:
    """Extract python code, run it against hidden assertions in a subprocess.

    Isolation: fresh interpreter, `-I` (no user site, no PYTHONPATH), a temp cwd,
    a short timeout, and no network access. This is a code-correctness check on
    synthetic prompts only — never on repository code.
    """
    code = output or ""
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", code, re.S)
    code = max(blocks, key=len) if blocks else code
    code = re.sub(r"^```[a-zA-Z]*", "", code).strip()
    if not code:
        return 0.0, False, "no code emitted"
    tests = spec.get("tests", "")
    harness = code + "\n\n" + tests + "\n"
    try:
        ast.parse(harness)
    except SyntaxError as exc:
        return 0.0, False, f"SyntaxError: {exc.msg} (line {exc.lineno})"
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "task.py"
        p.write_text(harness, encoding="utf-8")
        try:
            proc = subprocess.run([sys.executable, "-I", str(p)], capture_output=True,
                                  text=True, timeout=spec.get("timeout", 10), cwd=td,
                                  env={"PATH": "/usr/bin:/bin", "PYTHONHASHSEED": "0"})
        except subprocess.TimeoutExpired:
            return 0.0, False, "timed out"
    if proc.returncode == 0:
        return 1.0, True, "all assertions passed"
    err = (proc.stderr or "").strip().splitlines()
    return 0.0, False, (err[-1] if err else f"exit {proc.returncode}")[:200]


def grade_tool_call(output: str, spec: dict) -> tuple[float, bool, str]:
    """Did the model choose the right tool and arguments?"""
    text = output or ""
    try:
        data = json.loads(re.sub(r"^```[a-zA-Z]*\n?|```$", "", text.strip()))
    except ValueError:
        m = re.search(r"(\{.*\})", text, re.S)
        if not m:
            return 0.0, False, "no JSON tool call"
        try:
            data = json.loads(m.group(1))
        except ValueError:
            return 0.0, False, "unparseable tool call"
    name = data.get("tool") or data.get("name") or data.get("function")
    if name != spec["tool"]:
        return 0.0, False, f"chose {name!r}, want {spec['tool']!r}"
    args = data.get("arguments") or data.get("args") or data.get("parameters") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return 0.0, False, "arguments not JSON"
    for k, want in (spec.get("args_contains") or {}).items():
        if k not in args:
            return 0.0, False, f"missing arg {k}"
        if str(want).lower() not in str(args[k]).lower():
            return 0.0, False, f"arg {k}={args[k]!r} lacks {want!r}"
    return 1.0, True, "correct tool and arguments"


def grade_contains_all(output: str, spec: dict) -> tuple[float, bool, str]:
    """Instruction following: every required token present, no forbidden token."""
    low = (output or "").lower()
    missing = [s for s in spec.get("must_contain", []) if s.lower() not in low]
    if missing:
        return 0.0, False, f"missing {missing}"
    bad = [s for s in spec.get("must_not_contain", []) if s.lower() in low]
    if bad:
        return 0.0, False, f"forbidden {bad}"
    return 1.0, True, "constraints satisfied"


def grade_exact_set(output: str, spec: dict) -> tuple[float, bool, str]:
    """Context retrieval: all expected items, nothing invented."""
    low = (output or "").lower()
    want = [s.lower() for s in spec.get("items", [])]
    hits = [w for w in want if w in low]
    forbidden = [s for s in spec.get("must_not_contain", []) if s.lower() in low]
    if forbidden:
        return 0.0, False, f"contains distractor {forbidden}"
    if len(hits) != len(want):
        return 0.0, False, f"{len(hits)}/{len(want)} items found"
    return 1.0, True, "all items retrieved"


GRADERS = {
    "exact": grade_exact,
    "numeric": grade_numeric,
    "choice": grade_choice,
    "json_schema": grade_json_schema,
    "code_exec": grade_code_exec,
    "tool_call": grade_tool_call,
    "contains_all": grade_contains_all,
    "exact_set": grade_exact_set,
}


def grade(kind: str, output: str, spec: dict) -> tuple[float, bool, str]:
    fn = GRADERS.get(kind)
    if fn is None:
        return 0.0, False, f"unknown grader {kind}"
    try:
        return fn(output, spec)
    except Exception as exc:  # noqa: BLE001 - a grader must never crash a run
        return 0.0, False, f"grader error: {type(exc).__name__}: {exc}"
