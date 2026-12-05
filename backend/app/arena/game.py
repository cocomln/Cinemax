from datetime import datetime, timedelta
from typing import Any
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.db.models import UserPredictionGuess, Title, HistoricalObservation


class DuplicateGuessError(ValueError):
    """Raised when a user already has an active unresolved guess for a title."""


class LockedPredictionError(ValueError):
    """Raised when attempting to modify an already locked prediction guess."""


class PredictionArenaService:
    """
    Cinemax Prediction Arena Game Service.
    Enables users to forecast 7-day popularity, lock predictions,
    prevent duplicates, resolve against actual recorded popularity snapshots,
    and maintain persisted accuracy leaderboards.
    """

    @staticmethod
    def submit_guess(
        db: Session,
        title_id: str,
        predicted_score: float,
        user_session_id: str = "anonymous",
        horizon_days: int = 7,
    ) -> UserPredictionGuess:
        clean_user = (user_session_id or "").strip()
        if not clean_user:
            raise ValueError("user_session_id cannot be empty.")
        if not (1 <= int(horizon_days) <= 30):
            raise ValueError("horizon_days must be between 1 and 30.")

        title = db.query(Title).filter_by(id=title_id).first()
        if not title:
            raise ValueError(f"Title {title_id} not found")

        # Duplicate submission prevention for unresolved predictions on the same title & horizon
        existing_active = (
            db.query(UserPredictionGuess)
            .filter(
                UserPredictionGuess.user_session_id == clean_user,
                UserPredictionGuess.title_id == title_id,
                UserPredictionGuess.horizon_days == int(horizon_days),
                UserPredictionGuess.actual_score.is_(None),
            )
            .first()
        )
        if existing_active:
            raise DuplicateGuessError(
                f"You already have a locked active {horizon_days}-day prediction for '{title.canonical_title}'."
            )

        current_score = float(title.current_popularity_score or 0.0)
        now = datetime.utcnow()
        deadline = now + timedelta(hours=12)
        target_date = now + timedelta(days=int(horizon_days))

        guess = UserPredictionGuess(
            title_id=title_id,
            user_session_id=clean_user,
            predicted_score=round(max(0.0, min(100.0, float(predicted_score))), 1),
            baseline_score_at_guess=current_score,
            horizon_days=int(horizon_days),
            target_date=target_date,
            deadline=deadline,
            is_locked=True,
        )
        db.add(guess)
        db.commit()
        db.refresh(guess)
        return guess

    @staticmethod
    def update_guess_score(
        db: Session, guess_id: str, new_predicted_score: float
    ) -> UserPredictionGuess:
        """
        Enforce immutable prediction locking: locked guesses cannot be modified.
        """
        guess = db.query(UserPredictionGuess).filter_by(id=guess_id).first()
        if not guess:
            raise ValueError(f"Guess {guess_id} not found")
        if guess.is_locked:
            raise LockedPredictionError(
                "Locked predictions cannot be modified after submission."
            )
        guess.predicted_score = round(
            max(0.0, min(100.0, float(new_predicted_score))), 1
        )
        db.commit()
        db.refresh(guess)
        return guess

    @staticmethod
    def resolve_completed_guesses(db: Session) -> int:
        """
        Evaluate guesses whose target_date has passed against actual recorded popularity.
        Prefers the closest HistoricalObservation on or after target_date; falls back to
        verified title.current_popularity_score if no newer snapshot exists yet.
        Points awarded = max(0, 100 - (abs(guess - actual) * 3))
        """
        now = datetime.utcnow()
        pending = (
            db.query(UserPredictionGuess)
            .filter(
                UserPredictionGuess.target_date <= now,
                UserPredictionGuess.actual_score.is_(None),
            )
            .all()
        )

        resolved_count = 0
        for g in pending:
            title = db.query(Title).filter_by(id=g.title_id).first()
            if not title:
                continue

            # Look for historical observation closest to or after target_date
            target_obs = (
                db.query(HistoricalObservation)
                .filter(
                    HistoricalObservation.title_id == g.title_id,
                    HistoricalObservation.metric_name == "popularity_score",
                    HistoricalObservation.timestamp >= g.target_date,
                    HistoricalObservation.data_quality_status == "verified",
                )
                .order_by(HistoricalObservation.timestamp.asc())
                .first()
            )

            actual: float | None = None
            if target_obs is not None:
                actual = float(target_obs.metric_value)
            elif title.current_popularity_score is not None and (
                title.popularity_source_coverage or 0.0
            ) > 0.0 or (title.current_popularity_score or 0.0) > 0.0:
                actual = float(title.current_popularity_score)

            if actual is not None:
                g.actual_score = round(actual, 1)
                error = abs(g.predicted_score - actual)
                g.accuracy_points = max(0.0, round(100.0 - (error * 3.0), 1))
                resolved_count += 1

        if resolved_count > 0:
            db.commit()
        return resolved_count

    @staticmethod
    def get_leaderboard(db: Session, limit: int = 20) -> list[dict[str, Any]]:
        """
        Return leaderboard ranked strictly by actual persisted resolved predictions.
        """
        results = (
            db.query(
                UserPredictionGuess.user_session_id,
                func.count(UserPredictionGuess.id).label("total_guesses"),
                func.sum(UserPredictionGuess.accuracy_points).label("total_score"),
                func.avg(UserPredictionGuess.accuracy_points).label("avg_accuracy"),
            )
            .filter(UserPredictionGuess.accuracy_points.isnot(None))
            .group_by(UserPredictionGuess.user_session_id)
            .order_by(
                func.sum(UserPredictionGuess.accuracy_points).desc(),
                func.avg(UserPredictionGuess.accuracy_points).desc(),
            )
            .limit(limit)
            .all()
        )

        leaderboard = []
        for idx, r in enumerate(results, start=1):
            leaderboard.append(
                {
                    "rank": idx,
                    "user_session_id": r[0],
                    "total_guesses": int(r[1]),
                    "total_score": round(float(r[2] or 0.0), 1),
                    "avg_accuracy": round(float(r[3] or 0.0), 1),
                }
            )
        return leaderboard


arena_service = PredictionArenaService()
