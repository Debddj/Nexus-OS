"""Deterministic evaluators for all 6 Nexus OS benchmark categories."""

from __future__ import annotations

import ast
import builtins
import json
import math
import re
from typing import Any

from packages.evaluations.models import BenchmarkCategory, EvalCase, EvaluatorOutcome

_ALLOWED_IMPORTS = frozenset(
    {
        "collections",
        "dataclasses",
        "datetime",
        "functools",
        "itertools",
        "json",
        "math",
        "re",
        "typing",
    }
)

_FORBIDDEN_CALLS = frozenset(
    {
        "__import__",
        "breakpoint",
        "compile",
        "delattr",
        "eval",
        "exec",
        "getattr",
        "globals",
        "input",
        "locals",
        "open",
        "setattr",
        "vars",
    }
)


def _restricted_import(
    name: str,
    globals_dict: dict[str, Any] | None = None,
    locals_dict: dict[str, Any] | None = None,
    fromlist: tuple[str, ...] = (),
    level: int = 0,
) -> Any:
    root = name.split(".")[0]
    if root not in _ALLOWED_IMPORTS or level != 0:
        raise ImportError(f"Disallowed import in benchmark sandbox: {name}")
    return builtins.__import__(name, globals_dict, locals_dict, fromlist, level)


_SAFE_BUILTINS: dict[str, Any] = {
    "__import__": _restricted_import,
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "filter": filter,
    "float": float,
    "frozenset": frozenset,
    "int": int,
    "isinstance": isinstance,
    "issubclass": issubclass,
    "len": len,
    "list": list,
    "map": map,
    "max": max,
    "min": min,
    "pow": pow,
    "range": range,
    "repr": repr,
    "reversed": reversed,
    "round": round,
    "set": set,
    "slice": slice,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "AssertionError": AssertionError,
    "Exception": Exception,
    "IndexError": IndexError,
    "KeyError": KeyError,
    "TypeError": TypeError,
    "ValueError": ValueError,
    "ZeroDivisionError": ZeroDivisionError,
    "True": True,
    "False": False,
    "None": None,
}

_CODE_FENCE_RE = re.compile(r"```(?:[a-zA-Z0-9_+-]+)?\s*\n(.*?)```", re.DOTALL)


def extract_fenced_block(text: str) -> str:
    """Extract content inside a markdown code fence if present, else strip text."""
    stripped = text.strip()
    match = _CODE_FENCE_RE.search(stripped)
    if match:
        return match.group(1).strip()
    return stripped


def _validate_python_ast(code: str) -> ast.Module:
    """Parse Python code and reject unsafe imports or builtin calls."""
    tree = ast.parse(code)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in _ALLOWED_IMPORTS:
                    raise ValueError(f"Disallowed import: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if node.level != 0 or mod not in _ALLOWED_IMPORTS:
                raise ValueError(f"Disallowed import from: {node.module}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in _FORBIDDEN_CALLS:
                raise ValueError(f"Disallowed call: {node.func.id}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise ValueError(f"Disallowed dunder attribute access: {node.attr}")
    return tree


def evaluate_python_code(case: EvalCase, response_text: str) -> EvaluatorOutcome:
    """Evaluate coding or error_correction output via AST check and deterministic assertions."""
    code = extract_fenced_block(response_text)
    if not code:
        return EvaluatorOutcome(passed=False, score=0.0, reason="Empty code output")

    try:
        tree = _validate_python_ast(code)
    except SyntaxError as exc:
        return EvaluatorOutcome(
            passed=False,
            score=0.0,
            reason=f"SyntaxError: {exc.msg} (line {exc.lineno})",
        )
    except ValueError as exc:
        return EvaluatorOutcome(passed=False, score=0.0, reason=str(exc))

    defined_names = {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }

    if isinstance(case.expected, str) and case.expected and case.expected not in defined_names:
        return EvaluatorOutcome(
            passed=False,
            score=0.0,
            reason=f"Expected symbol '{case.expected}' not defined (found: {sorted(defined_names)})",
            details={"defined_symbols": sorted(defined_names)},
        )

    if not case.test_assertions:
        return EvaluatorOutcome(
            passed=True,
            score=1.0,
            reason="AST syntax and symbol check passed",
            details={"defined_symbols": sorted(defined_names)},
        )

    namespace: dict[str, Any] = {"__builtins__": _SAFE_BUILTINS}
    try:
        exec(compile(tree, filename=f"<{case.case_id}>", mode="exec"), namespace)  # noqa: S102
    except Exception as exc:  # noqa: BLE001
        return EvaluatorOutcome(
            passed=False,
            score=0.0,
            reason=f"Runtime error executing submission: {type(exc).__name__}: {exc}",
        )

    passed_assertions = 0
    failures: list[str] = []
    for idx, assertion_src in enumerate(case.test_assertions):
        try:
            assert_tree = ast.parse(assertion_src, mode="exec")
            exec(  # noqa: S102
                compile(assert_tree, filename=f"<{case.case_id}:assert_{idx}>", mode="exec"),
                namespace,
            )
            passed_assertions += 1
        except Exception as exc:  # noqa: BLE001
            failures.append(f"assertion[{idx}] failed: {type(exc).__name__}: {exc}")

    total = len(case.test_assertions)
    score = passed_assertions / total
    passed = passed_assertions == total
    reason = (
        f"Passed {passed_assertions}/{total} assertions"
        if passed
        else "; ".join(failures[:3])
    )
    return EvaluatorOutcome(
        passed=passed,
        score=score,
        reason=reason,
        details={
            "passed_assertions": passed_assertions,
            "total_assertions": total,
            "failures": failures,
        },
    )


_EXPLICIT_ANSWER_RE = re.compile(
    r"(?:final\s+answer|answer)\s*[:=]\s*([^\n]+)",
    re.IGNORECASE,
)
_BOXED_RE = re.compile(r"\\boxed\{([^}]+)\}")
_NUMBER_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


def _extract_reasoning_candidate(text: str) -> str:
    """Extract the most likely final answer span from a reasoning response."""
    stripped = text.strip()
    boxed = _BOXED_RE.findall(stripped)
    if boxed:
        return boxed[-1].strip()
    explicit = _EXPLICIT_ANSWER_RE.findall(stripped)
    if explicit:
        return explicit[-1].strip().rstrip(".")
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    return lines[-1].rstrip(".") if lines else ""


def _parse_number(text: str) -> float | None:
    cleaned = text.replace(",", "").strip()
    matches = _NUMBER_RE.findall(cleaned)
    if not matches:
        return None
    try:
        return float(matches[-1])
    except ValueError:
        return None


def evaluate_reasoning(case: EvalCase, response_text: str) -> EvaluatorOutcome:
    """Evaluate reasoning outputs with deterministic numeric or normalized exact checks."""
    if not response_text.strip():
        return EvaluatorOutcome(passed=False, score=0.0, reason="Empty reasoning output")

    candidate = _extract_reasoning_candidate(response_text)
    expected = case.expected

    if isinstance(expected, (int, float)) or (
        isinstance(expected, str) and _NUMBER_RE.fullmatch(expected.strip().replace(",", ""))
    ):
        expected_num = float(str(expected).replace(",", "").strip())
        actual_num = _parse_number(candidate)
        if actual_num is None:
            return EvaluatorOutcome(
                passed=False,
                score=0.0,
                reason=f"No numeric answer found in '{candidate}' (expected {expected_num})",
            )
        tolerance = 1e-6 if float(expected_num).is_integer() else 1e-3
        matched = math.isclose(actual_num, expected_num, rel_tol=0.0, abs_tol=tolerance)
        return EvaluatorOutcome(
            passed=matched,
            score=1.0 if matched else 0.0,
            reason=(
                f"Matched numeric answer {expected_num}"
                if matched
                else f"Expected {expected_num}, got {actual_num}"
            ),
            details={"expected": expected_num, "actual": actual_num, "candidate": candidate},
        )

    expected_norm = re.sub(r"\s+", " ", str(expected).strip().lower())
    candidate_norm = re.sub(r"\s+", " ", candidate.strip().lower())
    matched = candidate_norm == expected_norm or (
        bool(expected_norm)
        and re.search(rf"(?<!\w){re.escape(expected_norm)}(?!\w)", candidate_norm) is not None
    )
    return EvaluatorOutcome(
        passed=matched,
        score=1.0 if matched else 0.0,
        reason=(
            f"Matched expected answer '{expected}'"
            if matched
            else f"Expected '{expected}', got '{candidate}'"
        ),
        details={"expected": str(expected), "candidate": candidate},
    )


def _json_type_matches(value: Any, expected_type: str) -> bool:
    if expected_type == "object":
        return isinstance(value, dict)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "boolean":
        return isinstance(value, bool)
    if expected_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected_type == "null":
        return value is None
    return True


def validate_json_schema(data: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Validate parsed JSON data against a subset of JSON Schema Draft-07/2020-12."""
    errors: list[str] = []

    schema_type = schema.get("type")
    if schema_type is not None:
        allowed_types = schema_type if isinstance(schema_type, list) else [schema_type]
        if not any(_json_type_matches(data, t) for t in allowed_types):
            errors.append(f"{path}: expected type {schema_type}, got {type(data).__name__}")
            return errors

    if "enum" in schema and data not in schema["enum"]:
        errors.append(f"{path}: value {data!r} not in enum {schema['enum']!r}")

    if "const" in schema and data != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}, got {data!r}")

    if isinstance(data, str):
        if "minLength" in schema and len(data) < schema["minLength"]:
            errors.append(f"{path}: string length {len(data)} < minLength {schema['minLength']}")
        if "maxLength" in schema and len(data) > schema["maxLength"]:
            errors.append(f"{path}: string length {len(data)} > maxLength {schema['maxLength']}")
        if "pattern" in schema and re.search(schema["pattern"], data) is None:
            errors.append(f"{path}: string {data!r} does not match pattern {schema['pattern']!r}")

    if isinstance(data, (int, float)) and not isinstance(data, bool):
        if "minimum" in schema and data < schema["minimum"]:
            errors.append(f"{path}: {data} < minimum {schema['minimum']}")
        if "maximum" in schema and data > schema["maximum"]:
            errors.append(f"{path}: {data} > maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and data <= schema["exclusiveMinimum"]:
            errors.append(f"{path}: {data} <= exclusiveMinimum {schema['exclusiveMinimum']}")
        if "exclusiveMaximum" in schema and data >= schema["exclusiveMaximum"]:
            errors.append(f"{path}: {data} >= exclusiveMaximum {schema['exclusiveMaximum']}")

    if isinstance(data, dict):
        for req_key in schema.get("required", []):
            if req_key not in data:
                errors.append(f"{path}: missing required property '{req_key}'")
        properties = schema.get("properties", {})
        for key, prop_schema in properties.items():
            if key in data and isinstance(prop_schema, dict):
                errors.extend(validate_json_schema(data[key], prop_schema, f"{path}.{key}"))
        additional = schema.get("additionalProperties", True)
        if additional is False:
            extra_keys = set(data.keys()) - set(properties.keys())
            if extra_keys:
                errors.append(f"{path}: unexpected properties {sorted(extra_keys)}")
        elif isinstance(additional, dict):
            for key, val in data.items():
                if key not in properties:
                    errors.extend(validate_json_schema(val, additional, f"{path}.{key}"))

    if isinstance(data, list):
        if "minItems" in schema and len(data) < schema["minItems"]:
            errors.append(f"{path}: array length {len(data)} < minItems {schema['minItems']}")
        if "maxItems" in schema and len(data) > schema["maxItems"]:
            errors.append(f"{path}: array length {len(data)} > maxItems {schema['maxItems']}")
        if schema.get("uniqueItems") and len({json.dumps(x, sort_keys=True) for x in data}) != len(data):
            errors.append(f"{path}: array items are not unique")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(data):
                errors.extend(validate_json_schema(item, item_schema, f"{path}[{idx}]"))

    return errors


def evaluate_structured_output(case: EvalCase, response_text: str) -> EvaluatorOutcome:
    """Parse JSON response and validate against expected JSON schema and values."""
    raw = extract_fenced_block(response_text)
    if not raw:
        return EvaluatorOutcome(passed=False, score=0.0, reason="Empty structured output")

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        return EvaluatorOutcome(
            passed=False,
            score=0.0,
            reason=f"Invalid JSON: {exc.msg} at pos {exc.pos}",
        )

    errors: list[str] = []
    if case.expected_schema:
        errors.extend(validate_json_schema(parsed, case.expected_schema))

    if isinstance(case.expected, dict) and isinstance(parsed, dict):
        for key, exp_val in case.expected.items():
            if parsed.get(key) != exp_val:
                errors.append(f"$.{key}: expected {exp_val!r}, got {parsed.get(key)!r}")
    elif isinstance(case.expected, dict) and not isinstance(parsed, dict):
        errors.append(f"$: expected dict, got {type(parsed).__name__}")

    passed = len(errors) == 0
    return EvaluatorOutcome(
        passed=passed,
        score=1.0 if passed else 0.0,
        reason="JSON schema and value validation passed" if passed else "; ".join(errors[:4]),
        details={"validation_errors": errors, "parsed": parsed},
    )


def _normalize_tool_calls(
    response_text: str,
    tool_calls: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Normalize provider tool_calls or fallback JSON tool call payloads."""
    normalized: list[dict[str, Any]] = []
    for tc in tool_calls or []:
        if "function" in tc and isinstance(tc["function"], dict):
            name = tc["function"].get("name", "")
            args = tc["function"].get("arguments", {})
        else:
            name = tc.get("name", "")
            args = tc.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {"_raw": args}
        if name:
            normalized.append({"name": name, "arguments": args if isinstance(args, dict) else {}})

    if normalized:
        return normalized

    raw = extract_fenced_block(response_text)
    if raw:
        try:
            payload = json.loads(raw)
            if isinstance(payload, dict):
                if "tool_call" in payload and isinstance(payload["tool_call"], dict):
                    payload = payload["tool_call"]
                if "name" in payload:
                    args = payload.get("arguments", {})
                    if isinstance(args, str):
                        args = json.loads(args)
                    if isinstance(args, dict):
                        normalized.append({"name": str(payload["name"]), "arguments": args})
        except (json.JSONDecodeError, TypeError):
            pass

    return normalized


def evaluate_tool_calling(
    case: EvalCase,
    response_text: str,
    tool_calls: list[dict[str, Any]] | None = None,
) -> EvaluatorOutcome:
    """Evaluate tool-call selection and argument accuracy."""
    expected_tc = case.expected_tool_call or {}
    expected_name = expected_tc.get("name", "")
    expected_args = expected_tc.get("arguments", {})
    required_args = expected_tc.get("required_args", list(expected_args.keys()))

    calls = _normalize_tool_calls(response_text, tool_calls)
    if not calls:
        return EvaluatorOutcome(
            passed=False,
            score=0.0,
            reason="No valid tool call found in response",
        )

    matching = [c for c in calls if c["name"] == expected_name] if expected_name else calls
    if not matching:
        found_names = [c["name"] for c in calls]
        return EvaluatorOutcome(
            passed=False,
            score=0.0,
            reason=f"Expected tool '{expected_name}', got {found_names}",
            details={"tool_calls": calls},
        )

    call = matching[0]
    args = call.get("arguments", {})
    missing = [k for k in required_args if k not in args]
    mismatches: list[str] = []
    for key, exp_val in expected_args.items():
        if key not in args:
            continue
        actual_val = args[key]
        if isinstance(exp_val, str) and isinstance(actual_val, str):
            if exp_val.strip().lower() != actual_val.strip().lower():
                mismatches.append(f"{key}: expected {exp_val!r}, got {actual_val!r}")
        elif actual_val != exp_val:
            mismatches.append(f"{key}: expected {exp_val!r}, got {actual_val!r}")

    if missing or mismatches:
        reasons = []
        if missing:
            reasons.append(f"missing args {missing}")
        reasons.extend(mismatches)
        return EvaluatorOutcome(
            passed=False,
            score=0.0,
            reason="; ".join(reasons),
            details={"tool_call": call, "missing": missing, "mismatches": mismatches},
        )

    return EvaluatorOutcome(
        passed=True,
        score=1.0,
        reason=f"Tool call '{call['name']}' matched expected name and arguments",
        details={"tool_call": call},
    )


def evaluate_context_retention(case: EvalCase, response_text: str) -> EvaluatorOutcome:
    """Evaluate needle-in-haystack and multi-fact recall accuracy."""
    if not response_text.strip():
        return EvaluatorOutcome(passed=False, score=0.0, reason="Empty context recall output")

    facts = list(case.required_facts)
    if not facts and case.expected:
        facts = list(case.expected) if isinstance(case.expected, list) else [str(case.expected)]

    if not facts:
        return EvaluatorOutcome(passed=True, score=1.0, reason="No required facts configured")

    haystack_lower = re.sub(r"\s+", " ", response_text.lower())
    matched: list[str] = []
    missed: list[str] = []
    for fact in facts:
        fact_norm = re.sub(r"\s+", " ", str(fact).strip().lower())
        if fact_norm and fact_norm in haystack_lower:
            matched.append(str(fact))
        else:
            missed.append(str(fact))

    score = len(matched) / len(facts)
    passed = len(missed) == 0
    reason = (
        f"Recalled all {len(facts)}/{len(facts)} facts"
        if passed
        else f"Recalled {len(matched)}/{len(facts)} facts; missed: {missed}"
    )
    return EvaluatorOutcome(
        passed=passed,
        score=score,
        reason=reason,
        details={"matched": matched, "missed": missed},
    )


def evaluate_case(
    case: EvalCase,
    response_text: str,
    tool_calls: list[dict[str, Any]] | None = None,
) -> EvaluatorOutcome:
    """Dispatch an evaluation case to the appropriate deterministic evaluator."""
    category = case.category
    if category in (BenchmarkCategory.CODING, BenchmarkCategory.ERROR_CORRECTION):
        return evaluate_python_code(case, response_text)
    if category == BenchmarkCategory.REASONING:
        return evaluate_reasoning(case, response_text)
    if category == BenchmarkCategory.STRUCTURED_OUTPUTS:
        return evaluate_structured_output(case, response_text)
    if category == BenchmarkCategory.TOOL_CALLING:
        return evaluate_tool_calling(case, response_text, tool_calls=tool_calls)
    if category == BenchmarkCategory.CONTEXT_RETENTION:
        return evaluate_context_retention(case, response_text)
    return EvaluatorOutcome(
        passed=False,
        score=0.0,
        reason=f"Unsupported benchmark category: {category}",
    )
