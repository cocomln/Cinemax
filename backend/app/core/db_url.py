import os
from pathlib import Path
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

SUPPORTED_DIALECTS = {"sqlite", "postgresql"}


def resolve_database_url(
    raw_url: str | None,
    default_sqlite_path: Path,
) -> tuple[URL, bool]:
    """
    Validate, normalize, and resolve a database URL for SQLAlchemy.

    Returns:
        (sqlalchemy_url_object, is_fallback_sqlite)

    Rules:
    - If raw_url is None, empty, or whitespace-only -> falls back to local SQLite.
    - If raw_url is explicitly configured -> validates syntax, scheme, and required
      connection attributes. Never falls back to SQLite when an explicit URL is invalid.
    - Never includes credentials in raised exception messages.
    """
    if raw_url is None or not raw_url.strip():
        sqlite_path = Path(default_sqlite_path).resolve()
        try:
            sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return make_url(f"sqlite:///{sqlite_path.as_posix()}"), True

    cleaned = raw_url.strip()

    # Strip accidental matching surrounding quotes (e.g., from pasted secret values)
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
        inner = cleaned[1:-1].strip()
        if not inner:
            raise ValueError(
                "Invalid DATABASE_URL: explicitly configured value is empty inside quotes."
            )
        cleaned = inner

    # Reject shell command prefixes like `psql '...'` accidentally copied from dashboards
    if cleaned.lower().startswith("psql "):
        raise ValueError(
            "Invalid DATABASE_URL: appears to contain a 'psql' CLI command instead of a connection URL."
        )

    # Normalize Heroku/Neon legacy postgres:// schemes for SQLAlchemy 2.0
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]
    elif cleaned.startswith("postgres+"):
        cleaned = "postgresql+" + cleaned[len("postgres+") :]

    try:
        url_obj = make_url(cleaned)
    except (ArgumentError, Exception) as exc:
        raise ValueError(
            "Invalid DATABASE_URL: could not parse SQLAlchemy database URL. "
            "Expected a valid 'sqlite:///...' or 'postgresql://...' connection string."
        ) from exc

    backend = url_obj.get_backend_name()
    if backend not in SUPPORTED_DIALECTS:
        raise ValueError(
            f"Unsupported DATABASE_URL dialect '{backend}'. "
            "Cinemax only supports 'sqlite' and 'postgresql'."
        )

    if backend == "postgresql":
        if not url_obj.host or not url_obj.host.strip():
            raise ValueError(
                "Invalid PostgreSQL DATABASE_URL: missing database host."
            )
        if not url_obj.database or not url_obj.database.strip():
            raise ValueError(
                "Invalid PostgreSQL DATABASE_URL: missing database name."
            )
    elif backend == "sqlite":
        db_name = url_obj.database
        if db_name and db_name != ":memory:":
            if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
                # Read-only deployment filesystem handled in session.py
                pass
            else:
                db_path = Path(db_name)
                if not db_path.is_absolute():
                    db_path = (Path.cwd() / db_path).resolve()
                db_path.parent.mkdir(parents=True, exist_ok=True)

    return url_obj, False


def mask_database_url(url_obj: URL | str) -> str:
    """Return a credential-safe representation of a SQLAlchemy URL."""
    if isinstance(url_obj, str):
        try:
            url_obj = make_url(url_obj)
        except Exception:
            return "<unparseable database URL>"
    return url_obj.render_as_string(hide_password=True)
