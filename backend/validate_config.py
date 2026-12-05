import os
import sys
from sqlalchemy import text
from app.core.config import settings
from app.db.session import engine, MASKED_DATABASE_URL
from app.db.init_db import init_db


def main() -> int:
    print("Cinemax Zero-Cost Configuration Check")
    print(f"Target Database: {MASKED_DATABASE_URL}")

    if settings.DATABASE_IS_SQLITE_FALLBACK:
        if os.getenv("GITHUB_ACTIONS") == "true":
            print(
                "NOTICE: DATABASE_URL secret is not configured. Running against ephemeral "
                "GitHub Actions SQLite storage (changes will not persist across workflow runs). "
                "Configure secrets.DATABASE_URL with a PostgreSQL URL for persistent updates."
            )
        else:
            print("Mode: Local SQLite fallback active (zero-cost local development).")
    else:
        print("Mode: Explicit persistent database URL validated.")

    optional_providers = {
        "TMDB": bool(settings.TMDB_API_KEY),
        "Reddit OAuth": bool(settings.REDDIT_CLIENT_ID and settings.REDDIT_CLIENT_SECRET),
        "X API v2": bool(settings.X_BEARER_TOKEN),
    }
    for provider, configured in optional_providers.items():
        status = "configured" if configured else "not set (graceful skip/public fallback)"
        print(f"Optional provider [{provider}]: {status}")

    try:
        init_db()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        print("Database initialization and connectivity verified successfully.")
        return 0
    except Exception as exc:
        print(f"ERROR: Database initialization or connectivity failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
