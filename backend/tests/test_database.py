import pytest
from pathlib import Path
from sqlalchemy import inspect, text
from app.core.db_url import resolve_database_url, mask_database_url
from app.db.session import build_engine
from app.db.init_db import init_db
from app.db.models import SourceRegistryEntry
from sqlalchemy.orm import sessionmaker


def test_missing_database_url_falls_back_to_sqlite(tmp_path):
    default_db = tmp_path / "nested" / "cinemax.db"
    url_obj, is_fallback = resolve_database_url(None, default_db)
    assert is_fallback is True
    assert url_obj.get_backend_name() == "sqlite"
    assert default_db.parent.exists()


def test_empty_and_whitespace_database_url_fall_back_to_sqlite(tmp_path):
    default_db = tmp_path / "cinemax.db"
    for raw in ("", "   ", "\t\n "):
        url_obj, is_fallback = resolve_database_url(raw, default_db)
        assert is_fallback is True
        assert url_obj.get_backend_name() == "sqlite"


def test_valid_sqlite_url_creates_missing_directory(tmp_path):
    target_db = tmp_path / "deep" / "dir" / "custom.db"
    raw = f"sqlite:///{target_db.as_posix()}"
    url_obj, is_fallback = resolve_database_url(raw, tmp_path / "default.db")
    assert is_fallback is False
    assert url_obj.get_backend_name() == "sqlite"
    assert target_db.parent.exists()

    eng, masked = build_engine(raw)
    assert "sqlite" in masked
    with eng.connect() as conn:
        assert conn.execute(text("SELECT 1")).scalar() == 1
    eng.dispose()


def test_valid_postgresql_url_and_secret_masking(tmp_path):
    raw = "postgresql://alice:TopSecretPass123@ep-cool-host.us-east-2.aws.neon.tech:5432/cinemaxdb?sslmode=require"
    url_obj, is_fallback = resolve_database_url(raw, tmp_path / "default.db")
    assert is_fallback is False
    assert url_obj.get_backend_name() == "postgresql"
    assert url_obj.host == "ep-cool-host.us-east-2.aws.neon.tech"
    assert url_obj.database == "cinemaxdb"
    masked = mask_database_url(url_obj)
    assert "TopSecretPass123" not in masked
    assert "ep-cool-host.us-east-2.aws.neon.tech" in masked


def test_postgres_scheme_is_normalized(tmp_path):
    raw = "postgres://bob:SecretPw99@db.example.com:5432/prod_db"
    url_obj, is_fallback = resolve_database_url(raw, tmp_path / "default.db")
    assert is_fallback is False
    assert url_obj.drivername == "postgresql"
    assert "SecretPw99" not in mask_database_url(url_obj)


@pytest.mark.parametrize(
    "bad_url,secret_token",
    [
        ("not-a-valid-database-url", None),
        ("postgresql://", None),
        ("postgres://user:SuperSecretToken1@onlyhost", "SuperSecretToken1"),
        ("mysql://user:SuperSecretToken2@localhost:3306/db", "SuperSecretToken2"),
        ("psql 'postgresql://user:SuperSecretToken3@host/db'", "SuperSecretToken3"),
        ('""', None),
    ],
)
def test_invalid_explicit_database_url_raises_without_fallback_or_leaks(tmp_path, bad_url, secret_token):
    with pytest.raises(ValueError) as exc_info:
        resolve_database_url(bad_url, tmp_path / "default.db")
    msg = str(exc_info.value)
    assert msg  # Clear error message exists
    if secret_token:
        assert secret_token not in msg


def test_database_initialization_is_repeatable_and_idempotent(tmp_path):
    db_file = tmp_path / "idempotent.db"
    eng, _ = build_engine(f"sqlite:///{db_file.as_posix()}")
    sf = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    # Run init_db twice cleanly
    init_db(target_engine=eng, session_factory=sf)
    init_db(target_engine=eng, session_factory=sf)

    inspector = inspect(eng)
    tables = set(inspector.get_table_names())
    assert {"titles", "episodes", "ratings", "social_metrics", "historical_observations", "predictions", "user_prediction_guesses", "source_registry"}.issubset(tables)

    session = sf()
    try:
        count = session.query(SourceRegistryEntry).count()
        assert count == 7
    finally:
        session.close()
        eng.dispose()
