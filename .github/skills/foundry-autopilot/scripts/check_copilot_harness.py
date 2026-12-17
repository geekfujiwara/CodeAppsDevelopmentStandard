"""Audit the Foundry Autopilot scaffold's Copilot SDK execution boundary."""

from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path


HOST_DISPATCH = {
    "_work_identity_reply": "work persona image and team knowledge graph",
    "record_feedback": "feedback intake",
    "build_presentation": "presentation from chat history",
    "handle_sharing_command": "owner-approved document sharing",
    "handle_daily_report": "Teams daily report request and delivery",
    "handle_natural_handoff": "natural Teams message handoff",
    "try_natural_owner_decision": "natural owner-approved document sharing",
    "followup": "meeting follow-up and approved outreach",
    "_complete_meeting_deadline": "meeting deadline and approved invitation",
}
BOUND_TOOL_NAMES = {
    "record_feedback": "record_feedback",
    "build_presentation": "create_presentation_from_conversation",
    "handle_sharing_command": "handle_sharing_command",
    "handle_daily_report": "process_daily_report",
    "handle_natural_handoff": "interpret_natural_handoff",
    "try_natural_owner_decision": "try_natural_owner_decision",
    "followup": "meeting_followup",
    "_complete_meeting_deadline": "meeting_deadline",
}
TOOL_IMPLEMENTATIONS = {
    "feedback_intake.py": {"record_feedback"},
    "native_foundry_tools.py": {"build_presentation"},
}
MODEL_METHODS = (".responses.create", ".chat.completions.create", ".messages.create",
                 ".generate_content", ".generate_content_stream", ".invoke_model")


def _fragments(node: ast.AST, assignments: dict[str, list[ast.AST]], seen: set[str] | None = None):
    seen = set() if seen is None else seen
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        yield "".join(_fragments(node.left, assignments, seen)) + "".join(
            _fragments(node.right, assignments, seen),
        )
        return
    for part in ast.walk(node):
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            yield part.value
        elif isinstance(part, ast.Name) and part.id not in seen:
            seen.add(part.id)
            for value in assignments.get(part.id, []):
                yield from _fragments(value, assignments, seen)


def _call_targets(node: ast.AST, aliases: dict[str, str], bindings: dict[str, ast.AST],
                  seen: frozenset[str] = frozenset()) -> set[str]:
    if isinstance(node, ast.Name):
        if node.id in bindings and node.id not in seen:
            return _call_targets(bindings[node.id], aliases, bindings, seen | {node.id})
        return {aliases.get(node.id, node.id)}
    if isinstance(node, ast.Attribute):
        return {f"{base}.{node.attr}" for base in _call_targets(node.value, aliases, bindings, seen)}
    return {ast.unparse(node)}


def require_project(target: Path) -> None:
    """Run before build/publication; finding no route is not permission to bypass the SDK."""
    findings = check_project(target)
    if findings:
        detail = "\n".join(f"{location}: {reason}" for location, reason in findings)
        raise ValueError(
            "Copilot Harness gate failed. Register the operation with the shared CopilotBrain "
            "or a restricted child session, then rerun the same scenario through the SDK. "
            "Do not replace a denied operation with another identity or blindly retry writes.\n" + detail
        )


def inspect_package(package: Path) -> list[tuple[str, str]]:
    findings: list[tuple[str, str]] = []
    expected = {
        "main.py": "create_and_run_host",
        "teammate_agent.py": "self._brain.ask",
        "copilot_brain.py": "CopilotClient",
    }
    for path in sorted(package.rglob("*.py")):
        relative = path.relative_to(package)
        # The upstream reference agent is not an entry point for this scaffold.
        if relative.as_posix() == "agent.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(relative))
        for node in ast.walk(tree):
            if ((isinstance(node, ast.ImportFrom) and (
                    (node.module or "").split(".")[-1] == "agent"
                    or (node.module is None and any(item.name == "agent" for item in node.names))))
                    or (isinstance(node, ast.Import)
                        and any(item.name.split(".")[-1] == "agent" for item in node.names))):
                findings.append((f"{relative}:{node.lineno}",
                                 "upstream reference agent must not be used by the SDK runtime"))
        aliases = {
            item.asname or item.name: f"{node.module}.{item.name}"
            for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
            for item in node.names
        }
        bindings = {
            target.id: assignment.value
            for assignment in ast.walk(tree) if isinstance(assignment, ast.Assign)
            and isinstance(assignment.value, (ast.Name, ast.Attribute))
            for target in assignment.targets if isinstance(target, ast.Name)
        }
        assignments: dict[str, list[ast.AST]] = {}
        for assignment in ast.walk(tree):
            if (isinstance(assignment, (ast.Assign, ast.AnnAssign))
                    and isinstance(assignment.value, (ast.Constant, ast.JoinedStr, ast.BinOp, ast.Name))):
                targets = assignment.targets if isinstance(assignment, ast.Assign) else [assignment.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        assignments.setdefault(target.id, []).append(assignment.value)
        scoped_visualization_calls = set()
        scoped_bound_calls = set()
        scoped_meeting_completion = set()
        if relative.as_posix() == "teammate_agent.py":
            registered_operations = {
                "process_daily_report": {"handle_daily_report"},
                "handle_sharing_command": {"handle_sharing_command", "try_natural_owner_decision"},
                "create_work_visualization": {"_work_identity_reply"},
                "create_presentation_from_verified_history": {"build_presentation"},
                "meeting_followup": {"followup"},
            }
            for scope in (node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)):
                for registration in ast.walk(scope):
                    if not (isinstance(registration, ast.Call)
                            and ast.unparse(registration.func) == "bound_operation_tool"
                            and len(registration.args) == 3
                            and isinstance(registration.args[0], ast.Constant)
                            and isinstance(registration.args[0].value, str)):
                        continue
                    operation = registration.args[1]
                    if isinstance(operation, ast.Lambda):
                        candidates = ast.walk(operation.body)
                    elif isinstance(operation, ast.Name):
                        definitions = [
                            node for node in scope.body
                            if isinstance(node, ast.AsyncFunctionDef) and node.name == operation.id
                        ]
                        if not definitions:
                            definitions = [
                                node for node in ast.walk(scope)
                                if isinstance(node, ast.AsyncFunctionDef) and node.name == operation.id
                            ]
                        candidates = ast.walk(definitions[0]) if len(definitions) == 1 else ()
                    else:
                        candidates = ()
                    allowed = registered_operations.get(registration.args[0].value, set())
                    scoped_bound_calls.update(
                        candidate for candidate in candidates if isinstance(candidate, ast.Call)
                        and ast.unparse(candidate.func).rsplit(".", 1)[-1] in allowed
                    )
            bound_helpers = [
                node for node in ast.walk(tree)
                if isinstance(node, ast.AsyncFunctionDef) and node.name == "_run_bound_sdk_tool"
            ]
            helper_verified = False
            if len(bound_helpers) == 1:
                helper = bound_helpers[0]
                handlers = [node for node in helper.body
                            if isinstance(node, ast.AsyncFunctionDef) and node.name == "execute"]
                registered = any(
                    isinstance(node, ast.Call) and ast.unparse(node.func) == "define_tool"
                    and any(kw.arg == "handler" and isinstance(kw.value, ast.Name) and kw.value.id == "execute"
                            for kw in node.keywords)
                    for node in ast.walk(helper)
                )
                isolated = any(
                    isinstance(node, ast.Call) and ast.unparse(node.func) == "self._brain.ask"
                    and any(kw.arg == "isolated" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                            for kw in node.keywords)
                    and any(kw.arg == "tools" and isinstance(kw.value, ast.List)
                            and any(isinstance(item, ast.Name) and item.id == "tool" for item in kw.value.elts)
                            for kw in node.keywords)
                    for node in ast.walk(helper)
                )
                executes_operation = len(handlers) == 1 and any(
                    isinstance(node, ast.Await) and isinstance(node.value, ast.Call)
                    and ast.unparse(node.value.func) == "operation"
                    for node in ast.walk(handlers[0])
                )
                helper_verified = registered and isolated and executes_operation
            if helper_verified:
                for call in ast.walk(tree):
                    if not (isinstance(call, ast.Call) and ast.unparse(call.func) == "self._run_bound_sdk_tool"
                            and len(call.args) >= 2 and isinstance(call.args[0], ast.Constant)
                            and isinstance(call.args[0].value, str)):
                        continue
                    operation = call.args[1]
                    if isinstance(operation, ast.Lambda):
                        candidates = ast.walk(operation.body)
                    elif isinstance(operation, ast.Name):
                        definitions = [
                            node for node in ast.walk(tree)
                            if isinstance(node, ast.AsyncFunctionDef) and node.name == operation.id
                        ]
                        candidates = ast.walk(definitions[0]) if len(definitions) == 1 else ()
                    else:
                        candidates = ()
                    for candidate in candidates:
                        if isinstance(candidate, ast.Call):
                            name = ast.unparse(candidate.func).rsplit(".", 1)[-1]
                            if BOUND_TOOL_NAMES.get(name) == call.args[0].value:
                                scoped_bound_calls.add(candidate)
                                if name == "_complete_meeting_deadline":
                                    scoped_meeting_completion.update(
                                        item for definition in ast.walk(tree)
                                        if isinstance(definition, ast.AsyncFunctionDef)
                                        and definition.name == "_complete_meeting_deadline"
                                        for item in ast.walk(definition)
                                    )
            for scope in ast.walk(tree):
                if not isinstance(scope, ast.AsyncFunctionDef) or scope.name != "_run_work_visualization_tool":
                    continue
                registered = any(
                    isinstance(node, ast.Call) and ast.unparse(node.func) == "define_tool"
                    and any(keyword.arg == "handler" and ast.unparse(keyword.value) == "visualize"
                            for keyword in node.keywords)
                    for node in ast.walk(scope)
                )
                if registered:
                    for handler in scope.body:
                        if isinstance(handler, ast.AsyncFunctionDef) and handler.name == "visualize":
                            scoped_visualization_calls.update(ast.walk(handler))
        entry = expected.get(relative.as_posix())
        found_entry = False
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            function = ast.unparse(node.func)
            if function == entry and (
                entry != "create_and_run_host" or any(
                    isinstance(arg, ast.Name) and arg.id == "TeammateAgent" for arg in node.args
                )
            ):
                found_entry = True
            name = function.rsplit(".", 1)[-1]
            reason = ""
            targets = _call_targets(node.func, aliases, bindings)
            if any(target.endswith(MODEL_METHODS) for target in targets):
                reason = "direct model call outside Copilot SDK"
            elif name in {"post", "request", "stream", "put", "urlopen", "Request"} and any(
                re_path in fragment
                for argument in [*node.args, *(keyword.value for keyword in node.keywords)]
                for fragment in _fragments(argument, assignments)
                for re_path in ("/responses", "/chat/completions", "/v1/messages", ":generateContent")
            ):
                reason = "direct model HTTP call outside Copilot SDK"
            elif (any(target.rsplit(".", 1)[-1] == "CopilotClient" for target in targets)
                  and relative.as_posix() != "copilot_brain.py"):
                reason = "separate Copilot SDK client outside the shared runtime adapter"
            elif name in {"create_session", "resume_session", "send_and_wait"} and relative.as_posix() != "copilot_brain.py":
                reason = "SDK session control outside the shared runtime adapter"
            elif (name == "handler" and isinstance(node.func, ast.Attribute)
                  and relative.as_posix() != "copilot_brain.py"):
                reason = "direct tool handler execution instead of Copilot SDK dispatch"
            elif name in {"__import__", "import_module"} and any(
                fragment.split(".", 1)[0] in {"openai", "anthropic", "copilot"}
                for argument in node.args for fragment in _fragments(argument, assignments)
            ):
                reason = "dynamic model/runtime import outside the reviewed adapter"
            elif (name in HOST_DISPATCH and name not in TOOL_IMPLEMENTATIONS.get(relative.as_posix(), ())
                  and node not in scoped_bound_calls
                  and not (name == "_work_identity_reply" and node in scoped_visualization_calls)):
                reason = f"host-side dispatch: {HOST_DISPATCH[name]}"
            elif (function == "meeting.complete" and node not in scoped_meeting_completion):
                reason = "host-side dispatch: direct meeting completion without the bound deadline tool"
            if reason:
                findings.append((f"{relative}:{node.lineno}", reason))
        if relative.as_posix() == "copilot_brain.py" and any(
            isinstance(node, ast.ClassDef) and node.name == "CopilotBrain" for node in ast.walk(tree)
        ):
            calls = {ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
            if not {"HarnessToolGate", "gate.authorize", "gate.begin", "gate.end"}.issubset(calls):
                findings.append((str(relative), "shared runtime must enforce the SDK invocation gate"))
            if not any(
                isinstance(node, ast.Assign) and ast.unparse(node.value) == "gate.tools"
                and any(ast.unparse(target) == "options['tools']" for target in node.targets)
                for node in ast.walk(tree)
            ):
                findings.append((str(relative), "custom tools must be registered through the SDK invocation gate"))
        if entry and not found_entry:
            findings.append((str(relative), f"expected shared runtime entry: {entry}"))
    return findings


def inspect_live_task_e2e(path: Path) -> list[tuple[str, str]]:
    location = f"scripts/{path.name}"
    if not path.is_file():
        return [(location, "missing natural entrusted-task E2E runner")]
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=location)
    turns = [
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "natural_turn"
    ]
    if len(turns) != 1:
        return [(f"{location}:natural_turn",
                 "expected exactly one natural_turn function in the live E2E runner")]
    if not any(
        isinstance(node, ast.Call) and ast.unparse(node.func).rsplit(".", 1)[-1] == "verify_harness_runtime"
        for node in ast.walk(turns[0])
    ):
        return [(f"{location}:natural_turn",
                 "each live Teams turn must verify same-trace Copilot Harness evidence")]
    return []


def inspect_natural_e2e(path: Path) -> list[tuple[str, str]]:
    location = f"scripts/{path.name}"
    if not path.is_file():
        return [(location, "missing natural Teams E2E runner")]
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=location)
    scopes = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    main = scopes.get("main")
    verify_sent = scopes.get("verify_sent_turn")
    if main and verify_sent:
        verifiers = {ast.unparse(call.func) for call in ast.walk(verify_sent) if isinstance(call, ast.Call)}
        sharing = {
            (ast.unparse(call.args[2]), ast.unparse(kw.value))
            for call in ast.walk(main)
            if isinstance(call, ast.Call) and ast.unparse(call.func) == "verify_sent_turn" and len(call.args) >= 3
            for kw in call.keywords if kw.arg == "bound_tools"
        }
        if "verify_harness_runtime" in verifiers and {
            ("collab_chat", "('handle_sharing_command',)"),
            ("owner_chat", "('try_natural_owner_decision',)"),
        } <= sharing:
            return []
    return [(location, "both participants' inbound sharing turns must verify their bound same-trace SDK tool")]


def check_project(target: Path) -> list[tuple[str, str]]:
    plan_path = target / "scaffold-plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    if not isinstance(plan, dict) or (plan.get("hosting"), plan.get("runtime")) != (
        "foundry-autopilot", "copilot-sdk",
    ):
        return [("scaffold-plan.json", "expected hosting=foundry-autopilot and runtime=copilot-sdk")]
    packages = sorted((target / "src").glob("*/agent_interface.py"))
    if len(packages) != 1:
        return [("src", "expected exactly one Foundry Autopilot package")]
    package = packages[0].parent
    missing = [name for name in ("main.py", "teammate_agent.py", "copilot_brain.py")
               if not (package / name).is_file()]
    if missing:
        return [("src", "missing runtime files: " + ", ".join(missing))]
    findings = inspect_package(package)
    runner = target / "scripts" / "test_durable_tasks_live.py"
    if not runner.is_file():
        source_runner = target / ".github" / "skills" / "foundry-autopilot" / "scripts" / runner.name
        if source_runner.is_file():
            runner = source_runner
    findings.extend(inspect_live_task_e2e(runner))
    findings.extend(inspect_natural_e2e(runner.with_name("test_natural_teammate_e2e.py")))
    for path in sorted((target / "src").rglob("*.py")):
        if package not in path.parents:
            findings.append((str(path.relative_to(target)), "Python runtime code must live in the audited package"))
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path("."))
    args = parser.parse_args()
    try:
        findings = check_project(args.target)
    except (OSError, ValueError, SyntaxError) as error:
        parser.exit(2, f"Audit could not run: {error}\n")
    for location, reason in findings:
        print(f"FAIL {location}: {reason}")
    print(f"Copilot SDK source audit: {len(findings)} findings. Live execution not verified.")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
