from datetime import datetime, timedelta
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.db.session import Base
from app.db.models import Title, HistoricalObservation
from app.arena.game import arena_service, DuplicateGuessError, LockedPredictionError


@pytest.fixture
def test_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


def test_prediction_arena_submission_locking_duplicate_and_scoring(test_db):
    title = Title(
        canonical_title="Arena Test Show",
        type="tv_series",
        current_popularity_score=60.0,
        popularity_source_coverage=0.5,
    )
    test_db.add(title)
    test_db.commit()

    # Submit user guess of 65.0
    guess = arena_service.submit_guess(
        db=test_db,
        title_id=title.id,
        predicted_score=65.0,
        user_session_id="user_alpha",
        horizon_days=7,
    )
    assert guess.is_locked is True
    assert guess.predicted_score == 65.0
    assert guess.baseline_score_at_guess == 60.0

    # Duplicate active guess by the same user for the same title & horizon is rejected
    with pytest.raises(DuplicateGuessError):
        arena_service.submit_guess(
            db=test_db,
            title_id=title.id,
            predicted_score=70.0,
            user_session_id="user_alpha",
            horizon_days=7,
        )

    # Locked guess cannot be modified
    with pytest.raises(LockedPredictionError):
        arena_service.update_guess_score(test_db, guess.id, 90.0)

    # Simulate target arrival: record historical observation at target window
    target_time = datetime.utcnow() - timedelta(hours=12)
    guess.target_date = datetime.utcnow() - timedelta(days=1)
    test_db.add(
        HistoricalObservation(
            title_id=title.id,
            metric_name="popularity_score",
            metric_value=64.0,
            observation_window="24h",
            timestamp=target_time,
            source="cinemax_multi_source",
            confidence=0.75,
            data_quality_status="verified",
        )
    )
    test_db.commit()

    resolved = arena_service.resolve_completed_guesses(test_db)
    assert resolved == 1
    test_db.refresh(guess)

    assert guess.actual_score == 64.0
    # Error = |65 - 64| = 1.0. Points = 100 - (1.0 * 3) = 97.0
    assert guess.accuracy_points == 97.0

    leaderboard = arena_service.get_leaderboard(test_db)
    assert len(leaderboard) == 1
    assert leaderboard[0]["user_session_id"] == "user_alpha"
    assert leaderboard[0]["total_score"] == 97.0
    assert leaderboard[0]["rank"] == 1
