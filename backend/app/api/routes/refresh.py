from datetime import timedelta
from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.db.models import Title, Episode, Rating, Prediction, SourceRegistryEntry
from app.models.schemas import RefreshStatusResponse

router = APIRouter(prefix="/refresh", tags=["Refresh Pipeline"])

_LAST_RUN_CACHE: dict = {}


@router.post("/trigger")
async def trigger_refresh(background_tasks: BackgroundTasks):
    """
    Manually trigger the midnight ingestion and ML recalculation pipeline.
    Runs asynchronously and idempotently in full backend environments.
    """
    try:
        from app.ingestion.pipeline import pipeline
    except ImportError as exc:
        raise HTTPException(
            status_code=501,
            detail=(
                f"Heavy ingestion dependencies unavailable in this lightweight runtime ({exc}). "
                "Run the scheduled GitHub Actions workflow or full backend worker instead."
            ),
        )

    async def _run_and_cache():
        res = await pipeline.run_pipeline()
        _LAST_RUN_CACHE.update(res)

    background_tasks.add_task(_run_and_cache)
    return {
        "status": "started",
        "message": "Cinemax refresh pipeline initiated in background.",
    }


@router.get("/status", response_model=RefreshStatusResponse)
def get_refresh_status(db: Session = Depends(get_db)):
    total_titles = db.query(func.count(Title.id)).scalar() or 0
    total_episodes = db.query(func.count(Episode.id)).scalar() or 0
    total_ratings = db.query(func.count(Rating.id)).scalar() or 0
    total_predictions = db.query(func.count(Prediction.id)).scalar() or 0

    active_sources = [
        e.provider_name
        for e in db.query(SourceRegistryEntry).filter_by(is_enabled=True).all()
    ]

    latest_sync_dt = db.query(func.max(SourceRegistryEntry.last_sync)).scalar()
    if _LAST_RUN_CACHE.get("last_refresh_utc"):
        last_utc = _LAST_RUN_CACHE["last_refresh_utc"]
        last_ist = _LAST_RUN_CACHE["last_refresh_ist"]
        status_str = _LAST_RUN_CACHE.get("status", "idle")
    elif latest_sync_dt is not None:
        ist_dt = latest_sync_dt + timedelta(hours=5, minutes=30)
        last_utc = latest_sync_dt.strftime("%Y-%m-%d %H:%M:%S UTC")
        last_ist = ist_dt.strftime("%Y-%m-%d %I:%M:%S %p IST")
        status_str = "synced"
    else:
        last_utc = "Scheduled for 18:30 UTC"
        last_ist = "Scheduled for 12:00 AM IST"
        status_str = "idle"

    return RefreshStatusResponse(
        status=status_str,
        message="Daily refresh runs automatically at 12:00 AM IST (18:30 UTC).",
        last_successful_refresh_ist=last_ist,
        last_successful_refresh_utc=last_utc,
        total_titles=int(total_titles),
        total_episodes=int(total_episodes),
        total_ratings=int(total_ratings),
        total_predictions=int(total_predictions),
        active_sources=active_sources,
    )
