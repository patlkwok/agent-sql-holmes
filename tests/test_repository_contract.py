from pathlib import Path

from agent_sql_holmes.config import PROJECT_ROOT, settings


def test_runtime_and_local_secrets_are_ignored() -> None:
    ignore_rules = {
        line.strip()
        for line in (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }

    assert "/runtime/" in ignore_rules
    assert ".env" in ignore_rules
    assert "!.env.example" in ignore_rules


def test_default_server_binding_is_loopback() -> None:
    assert settings.host == "127.0.0.1"


def test_runtime_directories_use_the_separate_runtime_tree() -> None:
    expected_runtime_root = (PROJECT_ROOT / "runtime").resolve()

    assert settings.runtime_root.resolve() == expected_runtime_root
    assert expected_runtime_root != Path(expected_runtime_root.anchor)


def test_project_root_is_the_checkout_even_when_package_is_installed() -> None:
    assert (PROJECT_ROOT / "pyproject.toml").is_file()
    assert (PROJECT_ROOT / "src" / "agent_sql_holmes").is_dir()
