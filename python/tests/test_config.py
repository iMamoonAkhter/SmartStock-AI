from pathlib import Path
from traceback import format_exception

import pytest
from pydantic import ValidationError
from pydantic_settings import SettingsError

from app.core.config import PYTHON_ROOT, Settings


def test_env_file_is_resolved_independently_of_working_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert Path(Settings.model_config["env_file"]) == PYTHON_ROOT / ".env"
    assert Path(Settings.model_config["env_file"]).is_absolute()


def test_secrets_are_redacted_in_settings_representation():
    settings = Settings(_env_file=None, database_url="mysql+pymysql://user:private-value@localhost/db")
    assert "private-value" not in repr(settings)


def test_wildcard_cors_configuration_is_rejected():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, frontend_origins=["*"])


def test_rejected_origin_credentials_are_absent_from_validation_errors():
    secret = "synthetic-origin-password"
    with pytest.raises(ValidationError) as captured:
        Settings(_env_file=None, frontend_origins=[f"http://user:{secret}@localhost:5173"])

    assert "CORS origins must be explicit HTTP(S) origins" in str(captured.value)
    assert secret not in str(captured.value)
    assert secret not in "".join(format_exception(captured.value))


def test_malformed_origins_json_does_not_leak_environment_value(monkeypatch):
    secret = "synthetic-malformed-json-password"
    monkeypatch.setenv("FRONTEND_ORIGINS", f'["http://user:{secret}@localhost:5173"')

    with pytest.raises(SettingsError) as captured:
        Settings(_env_file=None)

    assert "frontend_origins" in str(captured.value)
    assert secret not in str(captured.value)
    assert secret not in "".join(format_exception(captured.value))
