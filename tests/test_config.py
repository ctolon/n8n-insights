import json
import os
import re

import pytest

from app.config import CONFIG_FIELDS, Config, Secrets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY = "k" * 40


@pytest.fixture
def files(tmp_path, monkeypatch):
    """Write a config and a secrets file and point the loader at them; nothing leaks in from the real environment."""
    for name in [n for n in os.environ if n.startswith("NI_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)  # no stray .env or config/ directory

    def write(config: dict | None = None, secrets: dict | None = None):
        secrets = {"database_url": "sqlite:///x", "secret_key": KEY} if secrets is None else secrets
        for env_var, data in (("NI_CONFIG_FILE", config or {}), ("NI_SECRETS_FILE", secrets)):
            path = tmp_path / f"{env_var}.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            monkeypatch.setenv(env_var, str(path))
    return write


def test_config_and_secrets_come_from_separate_json_files(files):
    files({"timezone": "Europe/Istanbul", "license_executions": 5000, "_comment": "ignored"},
          {"database_url": "sqlite:///from-file", "secret_key": KEY, "ldap_bind_password": "pw"})
    c = Config()
    assert (c.timezone, c.license_executions, c.auth_mode) == ("Europe/Istanbul", 5000, "ldap")
    assert c.secrets.database_url.get_secret_value() == "sqlite:///from-file"
    assert c.secrets.ldap_bind_password.get_secret_value() == "pw"


def test_environment_overrides_the_files(files, monkeypatch):
    files({"timezone": "Europe/Istanbul"})
    monkeypatch.setenv("NI_TIMEZONE", "UTC")
    monkeypatch.setenv("NI_DATABASE_URL", "sqlite:///from-env")
    c = Config()
    assert c.timezone == "UTC" and c.secrets.database_url.get_secret_value() == "sqlite:///from-env"


def test_secrets_never_appear_in_dumps_or_repr(files):
    files()
    c = Config()
    assert KEY not in repr(c) and KEY not in repr(c.secrets) and KEY not in c.model_dump_json()
    assert "secrets" not in c.model_dump()


def test_json_lists_are_accepted_for_list_like_settings(files):
    files({"license_excluded_modes": ["manual", "error"], "redact_extra_keys": ["customerNo"],
           "redact_extra_patterns": ["SP-\\d{6}"]})
    c = Config()
    assert c.license_excluded_modes == "manual,error" and c.redact_extra_keys == "customerNo"
    assert json.loads(c.redact_extra_patterns) == ["SP-\\d{6}"]


def test_mistakes_in_the_files_are_reported(files, monkeypatch):
    files({"timezon": "UTC"})
    with pytest.raises(ValueError, match="unknown setting.*timezon"):
        Config()
    files({"database_url": "sqlite:///x"})
    with pytest.raises(ValueError, match="database_url belong.*secrets file"):
        Config()
    files(secrets={"database_url": "sqlite:///x", "secret_key": KEY, "timezone": "UTC"})
    with pytest.raises(ValueError, match="timezone belong.*config file"):
        Config()
    monkeypatch.setenv("NI_CONFIG_FILE", "does-not-exist.json")
    with pytest.raises(FileNotFoundError):
        Config()


def test_example_files_are_valid():
    def load(name):
        with open(os.path.join(ROOT, "config", name), encoding="utf-8") as fh:
            return {k: v for k, v in json.load(fh).items() if not k.startswith("_")}
    config, secrets = load("config.example.json"), load("secrets.example.json")
    assert set(config) <= CONFIG_FIELDS and set(secrets) <= set(Secrets.model_fields)
    Config(secrets=Secrets(**secrets), **config)


def test_every_setting_is_in_the_configuration_reference():
    with open(os.path.join(ROOT, "docs", "configuration.md"), encoding="utf-8") as fh:
        documented = set(re.findall(r"^\| `([a-z0-9_]+)`", fh.read(), re.M))
    assert documented == CONFIG_FIELDS | set(Secrets.model_fields)
