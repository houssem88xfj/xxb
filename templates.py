"""Built-in task templates that improve task framing without granting capabilities."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TaskTemplate:
    """A named instruction prefix for a common software-engineering task."""

    name: str
    description: str
    instructions: str
    pro_only: bool = False


_TEMPLATES = (
    TaskTemplate(
        "feature", "Implement a feature with tests",
        "Implement the requested feature in the existing project. First inspect the architecture "
        "and conventions, then make the smallest coherent change. Add or update automated tests, "
        "preserve backward compatibility unless the request explicitly changes it, and report "
        "all verification performed and remaining limitations.",
    ),
    TaskTemplate(
        "bugfix", "Find and fix a defect",
        "Reproduce and isolate the defect before changing code. Identify the root cause, add a "
        "regression test that fails before the fix, apply the smallest safe correction, and run "
        "the relevant tests plus the broader suite when feasible. Do not hide or weaken failures.",
    ),
    TaskTemplate(
        "refactor", "Refactor without changing behavior",
        "Refactor the requested area while preserving externally observable behavior. Inspect call "
        "sites and tests first, keep changes incremental, avoid unrelated rewrites, and demonstrate "
        "behavior preservation with tests. Explain any unavoidable behavior change.",
    ),
    TaskTemplate(
        "tests", "Improve test coverage",
        "Audit the requested area for untested behavior and boundary conditions. Add deterministic "
        "unit and integration tests, including failure paths and security-relevant edge cases. Do "
        "not change production behavior merely to satisfy a test; explain coverage gaps that need "
        "external infrastructure.",
    ),
    TaskTemplate(
        "security-review", "Review security and remediate verified issues",
        "Perform a threat-oriented review of the requested scope. Trace trust boundaries, input "
        "validation, filesystem access, subprocess execution, network access, secrets, and failure "
        "handling. Distinguish exploitable findings from theoretical risks, add regression tests, "
        "and never claim a security guarantee that the code does not enforce.",
    ),
    TaskTemplate(
        "documentation", "Update accurate user and developer documentation",
        "Update documentation to match the actual implementation. Verify command names, options, "
        "defaults, examples, compatibility, and limitations against source code and tests. Remove "
        "stale claims and clearly label behavior that has not been validated.",
    ),
    TaskTemplate(
        "add_tests", "Generate pytest tests for an existing Python file",
        "Generate focused pytest tests for the requested existing Python source file. First use "
        "list_files if the target path is uncertain, then read_file the target module and relevant "
        "existing tests before designing cases. Identify its public functions, classes, inputs, "
        "outputs, exceptions, edge cases, and filesystem or subprocess effects. Add tests only; "
        "do not modify production code unless the user separately asks for a fix. Reuse the "
        "project's pytest conventions, keep tests deterministic and offline, avoid network calls "
        "and destructive side effects, and use fixtures or mocks for external dependencies. "
        "Run the relevant tests with run_tests, inspect failures, and correct the tests rather "
        "than weakening assertions or skipping meaningful cases.",
        pro_only=True,
    ),
)

TEMPLATES = {template.name: template for template in _TEMPLATES}


def list_templates(*, pro: bool = False) -> tuple[TaskTemplate, ...]:
    """Return templates in stable order, hiding Pro-only templates unless enabled."""
    return tuple(template for template in _TEMPLATES if pro or not template.pro_only)


def apply_template(name: str | None, task: str, *, pro: bool = False) -> str:
    """Apply a known template to a bounded user task, enforcing Pro access."""
    if not isinstance(task, str) or not task.strip():
        raise ValueError("المهمة فارغة / Task cannot be empty")
    if len(task) > 20_000:
        raise ValueError("المهمة تتجاوز 20000 محرف / Task exceeds 20000 characters")
    if name is None:
        return task.strip()
    template = TEMPLATES.get(name)
    if template is None:
        raise ValueError(f"قالب غير معروف / Unknown task template: {name}")
    if template.pro_only and not pro:
        raise ValueError("قالب Pro يتطلب تفعيل Pro / This template requires Pro to be enabled")
    combined = (
        f"Task mode: {template.name}\n{template.instructions}\n\n"
        f"User request:\n{task.strip()}"
    )
    if len(combined) > 20_000:
        raise ValueError("المهمة بعد تطبيق القالب تتجاوز 20000 محرف / Templated task exceeds 20000 characters")
    return combined
