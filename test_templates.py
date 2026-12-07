from __future__ import annotations

import pytest

from oikentic.templates import apply_template, list_templates


def test_templates_are_unique_and_apply_instructions() -> None:
    templates = list_templates()
    names = [item.name for item in templates]
    assert len(names) == len(set(names))
    assert {"feature", "bugfix", "refactor", "tests", "security-review", "documentation"} <= set(names)
    task = apply_template("bugfix", "Fix a crash")
    assert "regression test" in task
    assert "User request:\nFix a crash" in task


def test_template_input_is_bounded_and_unknown_template_rejected() -> None:
    with pytest.raises(ValueError, match="20000"):
        apply_template("feature", "x" * 20_001)
    with pytest.raises(ValueError, match="Unknown task template"):
        apply_template("unknown", "Do something")
    with pytest.raises(ValueError, match="Task cannot be empty"):
        apply_template(None, "  ")


def test_templated_output_respects_final_task_limit() -> None:
    with pytest.raises(ValueError, match="Templated task exceeds"):
        apply_template("security-review", "x" * 20_000)


def test_add_tests_template_is_pro_gated_and_inspects_target_before_writing() -> None:
    names_without_pro = {item.name for item in list_templates()}
    names_with_pro = {item.name for item in list_templates(pro=True)}
    assert "add_tests" not in names_without_pro
    assert "add_tests" in names_with_pro

    with pytest.raises(ValueError, match="requires Pro"):
        apply_template("add_tests", "Generate tests for src/module.py")

    task = apply_template("add_tests", "Generate tests for src/module.py", pro=True)
    assert "read_file the target module" in task
    assert "Add tests only" in task
    assert "Run the relevant tests with run_tests" in task
    assert "avoid network calls" in task
