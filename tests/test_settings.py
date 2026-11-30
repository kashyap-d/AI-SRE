from app.settings import Settings


def test_langfuse_base_url_alias(monkeypatch) -> None:
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://us.cloud.langfuse.com")
    assert Settings(_env_file=None).langfuse_host == "https://us.cloud.langfuse.com"


def test_secrets_are_masked(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:supersecret@h:6543/db")
    s = Settings(_env_file=None)
    assert "supersecret" not in repr(s)
    assert s.database_url.get_secret_value().endswith("6543/db")
