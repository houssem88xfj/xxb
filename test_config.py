from __future__ import annotations

from pathlib import Path

import pytest

from oikentic.config import ConfigError, load_config


def test_default_config_is_local_and_expected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    config = load_config()
    assert config.model == "qwen2.5-coder:7b"
    assert config.base_url == "http://localhost:11434/v1"
    assert config.workspace_root == tmp_path
    assert config.max_steps == 15


def test_yaml_and_environment_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("model: local-model\nmax_steps: 9\nworkspace_root: .\n", encoding="utf-8")
    monkeypatch.setenv("OIKENTIC_MAX_STEPS", "11")
    config = load_config(path)
    assert config.model == "local-model"
    assert config.max_steps == 11


def test_remote_endpoint_rejected_by_default(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("base_url: http://api.example.com/v1\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_remote_endpoint_requires_https_and_explicit_opt_in(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(
        "base_url: https://api.example.com/v1\nallow_remote_base_url: true\n",
        encoding="utf-8",
    )
    assert load_config(path).allow_remote_base_url is True
    path.write_text(
        "base_url: http://api.example.com/v1\nallow_remote_base_url: true\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_config(path)


def test_invalid_bounds_and_unknown_keys_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("max_steps: 0\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)
    path.write_text("unrecognized: true\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_config_display_redacts_api_key(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("api_key: top-secret\n", encoding="utf-8")
    assert load_config(path).public_dict()["api_key"] == "***"


def test_mandatory_safety_approvals_cannot_be_disabled(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("require_approval: []\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="Mandatory safety approvals"):
        load_config(path)


def test_log_directory_must_remain_inside_workspace(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(f"log_dir: {tmp_path.parent / 'outside-logs'}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="inside workspace"):
        load_config(path)


def test_cli_workspace_override_is_relative_to_current_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / "settings"
    run_dir = tmp_path / "runner"
    config_dir.mkdir()
    run_dir.mkdir()
    config_file = config_dir / "agent.yaml"
    config_file.write_text("workspace_root: .\n", encoding="utf-8")
    monkeypatch.chdir(run_dir)

    config = load_config(config_file, workspace_override="./repo")

    assert config.workspace_root == (run_dir / "repo").resolve()

def test_remote_subdomain_of_localhost_is_not_trusted_by_default(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("base_url: http://attacker.localhost/v1\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_workspace_environment_override_is_relative_to_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / "config"
    current = tmp_path / "current"
    config_dir.mkdir()
    current.mkdir()
    config_file = config_dir / "agent.yaml"
    config_file.write_text("workspace_root: .\n", encoding="utf-8")
    monkeypatch.chdir(current)
    monkeypatch.setenv("OIKENTIC_WORKSPACE", "./workspace-from-env")

    config = load_config(config_file)

    assert config.workspace_root == (current / "workspace-from-env").resolve()


def test_non_string_workspace_and_log_paths_raise_config_error(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("workspace_root: [not, a, path]\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="workspace_root must be a path string"):
        load_config(path)
    path.write_text("log_dir: {invalid: mapping}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="log_dir must be a path string"):
        load_config(path)


def test_oversized_model_and_endpoint_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("model: " + "x" * 300 + "\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="Model name"):
        load_config(path)
    path.write_text("base_url: http://localhost/" + "x" * 2100 + "\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="base_url"):
        load_config(path)


def test_yaml_duplicate_keys_are_rejected_at_all_levels(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(
        "allow_remote_base_url: false\nallow_remote_base_url: true\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_config(path)
    path.write_text(
        "feature_flags:\n  project_memory: false\n  project_memory: true\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_config(path)


def test_feature_defaults_and_environment_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    config = load_config()
    assert config.feature_flags["repo_map_ast"] is True
    assert config.feature_flags["task_templates"] is True
    assert config.feature_flags["multi_step_plan_review"] is False
    assert config.feature_flags["project_memory"] is False
    assert config.pro is False

    monkeypatch.setenv("OIKENTIC_REVIEW_EVERY_STEP", "yes")
    monkeypatch.setenv("OIKENTIC_PROJECT_MEMORY", "true")
    monkeypatch.setenv("OIKENTIC_REPO_MAP_AST", "false")
    config = load_config()
    assert config.feature_flags["multi_step_plan_review"] is True
    assert config.feature_flags["project_memory"] is True
    assert config.feature_flags["repo_map_ast"] is False


def test_invalid_feature_environment_boolean_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OIKENTIC_REVIEW_EVERY_STEP", "sometimes")
    with pytest.raises(ConfigError, match="Invalid boolean environment value"):
        load_config()


def test_invalid_api_url_characters_port_and_header_key_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text('base_url: "http://localhost:99999/v1"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="port"):
        load_config(path)
    path.write_text('base_url: "http://localhost/v1\\nextra"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid characters"):
        load_config(path)
    path.write_text('api_key: "bad\\nheader"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="HTTP header"):
        load_config(path)


def test_pro_defaults_to_false_and_can_be_enabled_by_yaml(tmp_path: Path) -> None:
    monkeypatch_path = tmp_path / "config.yaml"
    monkeypatch_path.write_text("pro: true\n", encoding="utf-8")
    assert load_config(tmp_path / "missing.yaml").pro is False
    assert load_config(monkeypatch_path).pro is True


def test_pro_can_be_enabled_or_disabled_by_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OIKENTIC_PRO", "true")
    assert load_config().pro is True
    monkeypatch.setenv("OIKENTIC_PRO", "false")
    assert load_config().pro is False
    monkeypatch.setenv("OIKENTIC_PRO", "maybe")
    with pytest.raises(ConfigError, match="OIKENTIC_PRO"):
        load_config()


def test_non_boolean_pro_configuration_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("pro: yes-ish\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="Invalid boolean configuration"):
        load_config(path)
