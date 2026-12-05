import os
import tempfile
from pathlib import Path
from pydantic import BaseModel, ConfigDict
from app.core.db_url import resolve_database_url, mask_database_url

BASE_DIR = Path(__file__).resolve().parent.parent.parent
IS_SERVERLESS = bool(os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))
WRITABLE_DIR = (Path(tempfile.gettempdir()) / "cinemax") if IS_SERVERLESS else BASE_DIR

DATA_DIR = WRITABLE_DIR / "data"
MODELS_DIR = WRITABLE_DIR / "models_store"
DEFAULT_SQLITE_PATH = WRITABLE_DIR / "cinemax.db"

for _d in (WRITABLE_DIR, DATA_DIR, MODELS_DIR):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


class Settings(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    PROJECT_NAME: str = "Cinemax"
    VERSION: str = "1.0.0"
    DESCRIPTION: str = "A free, data-driven entertainment intelligence platform for movies, television shows, and anime."

    BASE_DIR: Path = BASE_DIR
    DATA_DIR: Path = DATA_DIR
    MODELS_DIR: Path = MODELS_DIR
    DEFAULT_SQLITE_PATH: Path = DEFAULT_SQLITE_PATH

    # Database configuration (Zero-cost: SQLite default, PostgreSQL optional)
    DATABASE_URL: str = ""
    DATABASE_IS_SQLITE_FALLBACK: bool = True

    # Scheduling & Timezone
    TIMEZONE: str = "Asia/Kolkata"
    MIDNIGHT_CRON_UTC: str = "30 18 * * *"  # 12:00 AM IST is 18:30 UTC previous day

    # Coverage window
    HISTORICAL_COVERAGE_START_YEAR: int = 1995

    # Popularity formula component weights (Sum = 1.0)
    WEIGHT_RECENT_VOLUME: float = 0.30
    WEIGHT_GROWTH_VELOCITY: float = 0.25
    WEIGHT_ENGAGEMENT: float = 0.20
    WEIGHT_SOURCE_BREADTH: float = 0.15
    WEIGHT_SUSTAINED_ACTIVITY: float = 0.10

    # Optional provider credentials (All zero-cost; features degrade gracefully if missing)
    TMDB_API_KEY: str | None = None
    REDDIT_CLIENT_ID: str | None = None
    REDDIT_CLIENT_SECRET: str | None = None
    REDDIT_USER_AGENT: str = "CinemaxIntelligence/1.0 (Zero-Cost Educational Platform)"
    X_BEARER_TOKEN: str | None = None

    # ML settings
    PREDICTION_HORIZON_DAYS: int = 7
    MIN_TRAINING_SAMPLES: int = 5

    @property
    def masked_database_url(self) -> str:
        return mask_database_url(self.DATABASE_URL)

    @classmethod
    def from_env(cls) -> "Settings":
        url_obj, is_fallback = resolve_database_url(
            os.getenv("DATABASE_URL"), DEFAULT_SQLITE_PATH
        )
        return cls(
            DATABASE_URL=url_obj.render_as_string(hide_password=False),
            DATABASE_IS_SQLITE_FALLBACK=is_fallback,
            TMDB_API_KEY=(os.getenv("TMDB_API_KEY") or "").strip() or None,
            REDDIT_CLIENT_ID=(os.getenv("REDDIT_CLIENT_ID") or "").strip() or None,
            REDDIT_CLIENT_SECRET=(os.getenv("REDDIT_CLIENT_SECRET") or "").strip() or None,
            REDDIT_USER_AGENT=(os.getenv("REDDIT_USER_AGENT") or "").strip()
            or "CinemaxIntelligence/1.0 (Zero-Cost Educational Platform)",
            X_BEARER_TOKEN=(os.getenv("X_BEARER_TOKEN") or "").strip() or None,
        )


settings = Settings.from_env()
