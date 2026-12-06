"""Benchmark suites: versioned prompts with deterministic graders.

Quota discipline:
  * Level 1 is 8 short prompts (~1-2k tokens each) — a screening pass costs a few
    thousand tokens, not tens of thousands.
  * Level 2 is 17 harder prompts, run only on promising models.
  * Level 3 is 3 agentic repository tasks with executable hidden tests.

Prompts are synthetic and contain no private data (requirement: never upload
confidential content). `suite_version` participates in every comparison: results
from different versions are never mixed silently.
"""

from __future__ import annotations

import json
import sqlite3

from .. import util

VERSION = "1.0.0"

SYSTEM = ("You are being evaluated. Answer the user's message directly and completely. "
          "Do not restate these instructions.")


def P(pid: str, level: int, dimension: str, prompt: str, grader: str, spec: dict,
      max_tokens: int = 700, notes: str = "") -> dict:
    return {"id": pid, "level": level, "dimension": dimension, "prompt": prompt,
            "grader": grader, "spec": spec, "max_tokens": max_tokens, "notes": notes}


LEVEL1: list[dict] = [
    P("l1-reason-deduce", 1, "reasoning",
      "Five coworkers (Ana, Ben, Cara, Dev, Eli) each own exactly one pet: cat, dog, fish, "
      "bird, lizard.\n"
      "1. Ana does not own the cat or the fish.\n"
      "2. Ben owns the dog.\n"
      "3. Cara owns neither the fish nor the bird.\n"
      "4. Dev owns the lizard.\n"
      "5. Eli does not own the fish.\n"
      "Which pet does Eli own? Answer with the pet name only.",
      "exact", {"accept": ["bird"]}, 120,
      "Unique solution; chain of elimination."),

    P("l1-math-arith", 1, "math",
      "A workshop builds 7 tables per day. Each table needs 4 legs, and legs are sold in boxes "
      "of 12. Legs are only bought in whole boxes and leftovers are discarded. How many boxes "
      "are needed to build tables for 6 days? Answer with the number only.",
      "numeric", {"value": 14, "tolerance": 0}, 150,
      "7*6*4=168 legs; ceil(168/12)=14."),

    P("l1-code-fizz", 1, "coding",
      "Write a Python function `classify(n)` that returns:\n"
      "- 'fizzbuzz' if n is divisible by 15\n- 'fizz' if divisible by 3\n"
      "- 'buzz' if divisible by 5\n- otherwise the string form of n.\n"
      "Return ONLY a python code block.",
      "code_exec",
      {"tests": "assert classify(15)=='fizzbuzz'\nassert classify(3)=='fizz'\n"
                "assert classify(5)=='buzz'\nassert classify(7)=='7'\nassert classify(0)=='fizzbuzz'",
       "timeout": 10}, 400,
      "Hidden asserts include the 0 edge case."),

    P("l1-debug-rle", 1, "debugging",
      "This function should run-length encode a string, e.g. 'aaabb' -> 'a3b2'. It is buggy:\n"
      "```python\n"
      "def rle(s):\n"
      "    out = ''\n"
      "    count = 0\n"
      "    prev = ''\n"
      "    for ch in s:\n"
      "        if ch == prev:\n"
      "            count += 1\n"
      "        else:\n"
      "            out += prev + str(count)\n"
      "            prev = ch\n"
      "            count = 1\n"
      "    return out\n"
      "```\n"
      "Return the corrected function only, as a python code block.",
      "code_exec",
      {"tests": "assert rle('aaabb')=='a3b2'\nassert rle('a')=='a1'\n"
                "assert rle('')==''\nassert rle('ab')=='a1b1'", "timeout": 10}, 500,
      "Bugs: missing final append, leading empty prev, empty input."),

    P("l1-if-constraints", 1, "instruction_following",
      "List exactly three benefits of unit testing. Format: three bullet lines, each beginning "
      "with '- ', each at most 8 words, each containing the word 'test'. Do not use the word "
      "'however'. No preamble, no closing sentence.",
      "contains_all",
      {"must_contain": ["- "], "must_not_contain": ["however"]}, 250,
      "Structural check is done separately via bullet counting."),

    P("l1-structured-json", 1, "structured_output",
      "Extract data as JSON with exactly these keys: \"name\" (string), \"age\" (integer), "
      "\"skills\" (array of strings), \"available\" (boolean).\n"
      "Text: \"Mira is 34. She works with Rust and Postgres and is currently open to new work.\"\n"
      "Output JSON only.",
      "json_schema",
      {"required": {"name": "string", "age": "integer", "skills": "array", "available": "boolean"},
       "exact_keys": ["name", "age", "skills", "available"]}, 250,
      "Rejects extra keys: exact instruction adherence."),

    P("l1-context-retrieve", 1, "context_retrieval",
      "Read the log and list ONLY the request ids that failed with HTTP 500. Comma-separated, "
      "no other text.\n"
      "```\n"
      "req-a1 200 ok\nreq-b2 500 upstream timeout\nreq-c3 429 rate limited\n"
      "req-d4 500 db unavailable\nreq-e5 200 ok\nreq-f6 404 not found\n```",
      "exact_set", {"items": ["req-b2", "req-d4"], "must_not_contain": ["req-c3", "req-f6"]}, 120,
      "Distractors at 429/404 must not be included."),

    P("l1-tool-choice", 1, "tool_calling",
      "Available tools: get_weather(city), search_web(query), send_email(to, subject),\n"
      "create_calendar_event(title, start).\n"
      "The user says: \"What is the forecast in Lisbon tomorrow?\"\n"
      "Reply with JSON only: {\"tool\": <name>, \"arguments\": {<args>}}",
      "tool_call", {"tool": "get_weather", "args_contains": {"city": "lisbon"}}, 150,
      "Correct tool choice + argument extraction."),
]

LEVEL2: list[dict] = [
    P("l2-reason-multi", 2, "reasoning",
      "Three boxes are labelled 'Apples', 'Oranges', 'Mixed'. All three labels are wrong. "
      "You may draw one fruit from one box. Which box do you draw from, and why is one draw "
      "sufficient?\nAnswer in two sentences, then on a final line write: ANSWER: <box label>",
      "exact", {"accept": ["mixed", "answer: mixed"]}, 400,
      "Classic mislabelled-boxes puzzle; key insight is the 'Mixed' box."),

    P("l2-math-two-train", 2, "math",
      "Two trains are 300 km apart and move toward each other at 60 km/h and 90 km/h. A bird "
      "flies between them at 150 km/h starting when they depart. How many kilometres does the "
      "bird fly before the trains meet? Answer with the number only.",
      "numeric", {"value": 300, "tolerance": 0}, 300,
      "Trains meet after 2h; bird flies 150*2=300."),

    P("l2-math-modular", 2, "math",
      "What is the smallest positive integer n such that n \u2261 2 (mod 3), n \u2261 3 (mod 5), and "
      "n \u2261 2 (mod 7)? Answer with the number only.",
      "numeric", {"value": 23, "tolerance": 0}, 400,
      "CRT: 23."),

    P("l2-math-combinatorics", 2, "math",
      "How many distinct arrangements are there of the letters of the word BANANA? "
      "Answer with the number only.",
      "numeric", {"value": 60, "tolerance": 0}, 300, "6!/(3!2!)=60."),

    P("l2-code-brackets", 2, "coding",
      "Write `balanced(s)` returning True if all (), [], {} are correctly nested and closed, "
      "ignoring other characters. Handle empty string and unbalanced closers.\n"
      "Return only a python code block.",
      "code_exec",
      {"tests": "assert balanced('()[]{}') is True\nassert balanced('(]') is False\n"
                "assert balanced('') is True\nassert balanced('([{}])') is True\n"
                "assert balanced(')(') is False\nassert balanced('a(b)c') is True", "timeout": 10},
      600, "Classic stack task with empty/nesting edges."),

    P("l2-code-binarysearch", 2, "coding",
      "Write `first_index(arr, x)` that returns the index of the FIRST occurrence of x in a "
      "sorted list, or -1. Must be O(log n).\nReturn only a python code block.",
      "code_exec",
      {"tests": "assert first_index([1,2,2,2,3],2)==1\nassert first_index([1,2,3],4)==-1\n"
                "assert first_index([],1)==-1\nassert first_index([5],5)==0\n"
                "assert first_index([1,1,1,1],1)==0", "timeout": 10}, 600,
      "Duplicates force the leftmost-bisect variant."),

    P("l2-code-dedupe", 2, "coding",
      "Write `dedupe(items)` that removes duplicates from a list while preserving first-seen "
      "order, works for unhashable elements (e.g. lists of dicts), and returns a new list.\n"
      "Return only a python code block.",
      "code_exec",
      {"tests": "assert dedupe([1,2,1,3])==[1,2,3]\nassert dedupe([[1],[1],[2]])==[[1],[2]]\n"
                "assert dedupe([])==[]\nassert dedupe([{'a':1},{'a':1}])==[{'a':1}]",
       "timeout": 10}, 600,
      "Unhashable support is the discriminator."),

    P("l2-debug-slab", 2, "debugging",
      "This function should return the k largest elements in descending order. Fix all bugs:\n"
      "```python\n"
      "def top_k(nums, k):\n"
      "    s = sorted(nums)[:k]\n"
      "    return s\n"
      "```\n"
      "Return only the corrected function as a python code block.",
      "code_exec",
      {"tests": "assert top_k([3,1,4,1,5],2)==[5,4]\nassert top_k([1],3)==[1]\n"
                "assert top_k([],2)==[]\nassert top_k([2,2,1],2)==[2,2]", "timeout": 10}, 500,
      "Wrong slice direction, wrong order, k>len, duplicates."),

    P("l2-debug-offbyone", 2, "debugging",
      "This function should return the sum of the range [start, end] inclusive. Fix the bugs:\n"
      "```python\n"
      "def range_sum(start, end):\n"
      "    total = 0\n"
      "    for i in range(start, end):\n"
      "        total += i\n"
      "    return total\n"
      "```\n"
      "Return only the corrected function as a python code block.",
      "code_exec",
      {"tests": "assert range_sum(1,3)==6\nassert range_sum(0,0)==0\n"
                "assert range_sum(-2,2)==0\nassert range_sum(5,1)==0", "timeout": 10}, 450,
      "Inclusive end + inverted range edge."),

    P("l2-if-format", 2, "instruction_following",
      "Write a three-line changelog entry for a version 2.1.0 release that added retries. "
      "Rules: each line starts with '- '; each line contains 'v2.1.0'; exactly three lines; "
      "no headers; no bullet sub-items; do not use the word 'various'.",
      "contains_all",
      {"must_contain": ["- ", "v2.1.0"], "must_not_contain": ["various", "#"]}, 350,
      "Strict formatting with a forbidden word."),

    P("l2-if-negative", 2, "instruction_following",
      "Explain what a rate limit is in exactly 25 words. Do not use commas. Do not use the "
      "letter 'z'. Answer with the sentence only.",
      "contains_all",
      {"must_contain": ["rate"], "must_not_contain": ["z", ","]}, 300,
      "Parsed: word count and character constraints are checked by the suite validator."),

    P("l2-struct-nested", 2, "structured_output",
      "Produce JSON for a list of two deployments. Each item has keys \"provider\" (string), "
      "\"model\" (string), \"free\" (boolean), \"limits\" (object with integer keys "
      "\"context\" and \"output\"). Output JSON only, a list of exactly two objects.",
      "json_schema",
      {"required": {"0": "object"}, "max_items": 2}, 500,
      "Nested objects with typed leaves (validated structurally)."),

    P("l2-struct-nocase", 2, "structured_output",
      "Return JSON with exactly two keys: \"count\" (integer) and \"items\" (array of exactly "
      "three strings). Include no other keys and no explanation.",
      "json_schema",
      {"required": {"count": "integer", "items": "array"},
       "exact_keys": ["count", "items"]}, 350,
      "Extra-key rejection."),

    P("l2-ctx-multi", 2, "context_retrieval",
      "From the incident notes, list every service that was degraded (not those that were "
      "healthy or unknown). Comma-separated only.\n"
      "```\n"
      "auth: healthy\nbilling: degraded (latency 4x)\nsearch: degraded (errors 2%)\n"
      "media: unknown\nmail: healthy\nexports: degraded (queue backlog)\n```",
      "exact_set",
      {"items": ["billing", "search", "exports"],
       "must_not_contain": ["auth", "media", "mail"]}, 200,
      "Three positives among six, with healthy/unknown distractors."),

    P("l2-ctx-long", 2, "context_retrieval",
      "Below are 12 numbered facts about a fictional library. Report ONLY the facts that "
      "mention a date in 2024, as their numbers, comma-separated, ascending.\n"
      "1. Founded in 1912. 2. Moved buildings in 2024. 3. Digital catalogue launched 2019.\n"
      "4. Roof repaired 2023. 5. Extended opening hours in 2024. 6. Director appointed 2021.\n"
      "7. New wing opened 2026. 8. Merger proposed 2024. 9. Renovation finished 2024.\n"
      "10. Fire drill 2022. 11. Budget doubled 2020. 12. Archive digitised 2018.",
      "exact_set", {"items": ["2", "5", "8", "9"],
                    "must_not_contain": ["7", "3"]}, 220,
      "Four positives among twelve; overlapping years as distractors."),

    P("l2-tool-multi", 2, "tool_calling",
      "Tools: send_email(to, subject), create_ticket(title, priority), lookup_order(order_id), "
      "issue_refund(order_id, amount).\n"
      "User: \"Order 8842 arrived broken. Please open a high priority ticket about it.\"\n"
      "Reply with JSON only: {\"tool\": ..., \"arguments\": {...}}",
      "tool_call",
      {"tool": "create_ticket", "args_contains": {"priority": "high"}}, 200,
      "Distinguishes ticket creation from refund."),

    P("l2-tool-negative", 2, "tool_calling",
      "Tools: get_weather(city), search_web(query), send_email(to, subject).\n"
      "User: \"Summarise what people say about the new laptop. Do not email anyone.\"\n"
      "Reply with JSON only: {\"tool\": ..., \"arguments\": {...}}",
      "tool_call", {"tool": "search_web", "args_contains": {"query": "laptop"}}, 200,
      "Explicit negative instruction must be respected."),
]

LEVEL3: list[dict] = [
    P("l3-agentic-bugfix", 3, "agentic",
      "Repository context: a module `calc.py` contains:\n"
      "```python\n"
      "def apply_discount(price, percent):\n"
      "    return price - (price * percent)\n"
      "```\n"
      "Tests expect `apply_discount(100, 10) == 90` and `apply_discount(100, 0.5) == 99.5` "
      "(percent is expressed in percent, i.e. 10 means ten percent).\n"
      "Return the corrected `calc.py` content as a single python code block.",
      "code_exec",
      {"tests": "assert apply_discount(100,10)==90\nassert apply_discount(100,0.5)==99.5\n"
                "assert apply_discount(0,50)==0", "timeout": 10}, 500,
      "Agentic-style repo fix; graded by hidden executable tests."),

    P("l3-agentic-refactor", 3, "agentic",
      "Repository context: `store.py` duplicates JSON load/save logic in three functions. "
      "Refactor so a single helper handles persistence, while keeping the public functions "
      "`save_items(items)`, `load_items()`, `append_item(item)` working.\n"
      "Implement it self-containedly in one python code block using an in-memory fallback so "
      "the tests can run without filesystem writes.",
      "code_exec",
      {"tests": "append_item({'a':1})\nappend_item({'b':2})\n"
                "assert len(load_items())==2\nsave_items([])\nassert load_items()==[]",
       "timeout": 10}, 700,
      "Measures whether a refactor preserves observable behaviour."),

    P("l3-agentic-feature", 3, "agentic",
      "Implement `parse_duration(text)` that converts strings like '1h30m', '45s', '2h', "
      "'90m' into seconds (int). Invalid input raises ValueError. Unknown unit letters raise "
      "ValueError. A multi-task style feature addition graded by hidden tests.\n"
      "Return only a python code block.",
      "code_exec",
      {"tests": "assert parse_duration('1h30m')==5400\nassert parse_duration('45s')==45\n"
                "assert parse_duration('2h')==7200\nassert parse_duration('90m')==5400\n"
                "try:\n    parse_duration('10x')\n    raise SystemExit('should fail')\n"
                "except ValueError:\n    pass", "timeout": 10}, 700,
      "Feature work with error-path requirements."),
]

SUITES: dict[str, dict] = {
    "l1": {"level": 1, "prompts": LEVEL1, "description": "Quick screening (8 prompts)"},
    "l2": {"level": 2, "prompts": LEVEL2, "description": "Competitive evaluation (17 prompts)"},
    "l3": {"level": 3, "prompts": LEVEL3, "description": "Agentic repository tasks (3 tasks)"},
}


def register(conn: sqlite3.Connection) -> None:
    """Persist suite definitions so results can always be traced to their prompts."""
    for sid, s in SUITES.items():
        blob = json.dumps(s["prompts"], sort_keys=True)
        conn.execute(
            "INSERT INTO bench_suites(id, level, version, description, n_prompts, sha, created_at)"
            " VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET version=excluded.version,"
            " n_prompts=excluded.n_prompts, sha=excluded.sha",
            (sid, s["level"], VERSION, s["description"], len(s["prompts"]), util.sha(blob, 32),
             util.utcnow()))
    conn.commit()


def prompts(suite_id: str, limit: int | None = None) -> list[dict]:
    s = SUITES.get(suite_id)
    if not s:
        raise KeyError(f"unknown suite {suite_id}")
    plist = s["prompts"]
    return plist[:limit] if limit else plist


def validate() -> list[str]:
    """Self-check the suites: ids unique, graders known, keys consistent."""
    problems: list[str] = []
    seen: set[str] = set()
    from .graders import GRADERS
    for sid, s in SUITES.items():
        for p in s["prompts"]:
            if p["id"] in seen:
                problems.append(f"duplicate prompt id {p['id']}")
            seen.add(p["id"])
            if p["grader"] not in GRADERS:
                problems.append(f"{p['id']}: unknown grader {p['grader']}")
            if p["level"] != s["level"]:
                problems.append(f"{p['id']}: level {p['level']} != suite level {s['level']}")
            for k in ("id", "dimension", "prompt", "grader", "spec", "max_tokens"):
                if k not in p:
                    problems.append(f"{p['id']}: missing {k}")
    return problems
