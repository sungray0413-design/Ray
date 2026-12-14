from core import config


def test_get_secret_from_env(monkeypatch):
    monkeypatch.setenv("RAY_TEST_SECRET", "  abc  ")
    assert config.get_secret("RAY_TEST_SECRET") == "abc"


def test_get_secret_default(monkeypatch):
    monkeypatch.delenv("RAY_TEST_MISSING", raising=False)
    assert config.get_secret("RAY_TEST_MISSING", "預設") == "預設"
