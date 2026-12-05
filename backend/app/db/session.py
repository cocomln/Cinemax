import os
import shutil
import tempfile
from pathlib import Path
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from app.core.config import settings
from app.core.db_url import resolve_database_url, mask_database_url


def build_engine(raw_url: str | None = None) -> tuple[Engine, str]:
    """
    Validate URL and construct a properly configured SQLAlchemy Engine.
    Returns (engine, masked_url_for_logging).
    """
    url_obj, _ = resolve_database_url(
        raw_url if raw_url is not None else os.getenv("DATABASE_URL"),
        settings.DEFAULT_SQLITE_PATH,
    )
    backend = url_obj.get_backend_name()
    connect_args: dict = {}
    engine_kwargs: dict = {"echo": False}

    if backend == "sqlite":
        connect_args = {"check_same_thread": False}
        # If running in serverless environment where workspace filesystem is read-only
        if (
            url_obj.database
            and url_obj.database != ":memory:"
            and (os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))
        ):
            tmp_db = Path(tempfile.gettempdir()) / "cinemax" / "cinemax.db"
            tmp_db.parent.mkdir(parents=True, exist_ok=True)
            if not tmp_db.exists():
                bundled = settings.BASE_DIR / "cinemax.db"
                if bundled.exists():
                    shutil.copyfile(bundled, tmp_db)
            url_obj = make_url(f"sqlite:///{tmp_db.as_posix()}")
    else:
        # PostgreSQL cloud connection settings (Neon, Supabase, Render)
        engine_kwargs.update(
            {
                "pool_pre_ping": True,
                "pool_recycle": 300,
            }
        )

    eng = create_engine(url_obj, connect_args=connect_args, **engine_kwargs)

    if backend == "sqlite":
        @event.listens_for(eng, "connect")
        def set_sqlite_pragma(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return eng, mask_database_url(url_obj)


engine, MASKED_DATABASE_URL = build_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()
