from datetime import datetime, timedelta
from app.ml.engine import PredictionEngine
from app.db.models import Title, HistoricalObservation


def test_ml_prediction_bounds_and_uncertainty(tmp_path):
    engine = PredictionEngine(models_dir=tmp_path)
    title = Title(
        canonical_title="Dune 3",
        type="movie",
        content_status="upcoming",
        current_popularity_score=68.5,
        popularity_growth_velocity=15.0,
        popularity_source_coverage=0.8,
        release_date="2026-12-01",
    )

    pred = engine.predict_7d(title)
    assert 0.0 <= pred["predicted_score"] <= 100.0
    assert pred["uncertainty_lower"] <= pred["predicted_score"] <= pred["uncertainty_upper"]
    assert "model_version" in pred
    assert pred["forecast_status"] == "baseline_insufficient_history"
    assert len(pred["contributing_factors"]) > 0


def test_ml_prediction_unavailable_when_no_popularity_data(tmp_path):
    engine = PredictionEngine(models_dir=tmp_path)
    title = Title(
        canonical_title="Unindexed Film",
        type="movie",
        content_status="released",
        current_popularity_score=0.0,
        popularity_source_coverage=0.0,
    )
    pred = engine.predict_7d(title)
    assert pred["forecast_status"] == "unavailable"
    assert pred["predicted_score"] == 0.0


def test_ml_historical_training_evaluation_and_persistence(tmp_path):
    engine = PredictionEngine(models_dir=tmp_path)
    base_time = datetime.utcnow() - timedelta(days=30)

    # Build 6 synthetic titles with 14 days of strictly chronological observations each
    titles = []
    for idx in range(6):
        t = Title(
            canonical_title=f"Sample Title {idx}",
            type="anime_series" if idx % 2 == 0 else "movie",
            content_status="ongoing" if idx % 2 == 0 else "released",
            current_popularity_score=50.0 + idx * 5.0,
            popularity_growth_velocity=8.0,
            popularity_source_coverage=0.75,
            release_date="2025-01-15",
        )
        obs = []
        for day in range(14):
            score = min(98.0, 40.0 + idx * 4.0 + day * 1.2)
            obs.append(
                HistoricalObservation(
                    metric_name="popularity_score",
                    metric_value=score,
                    observation_window="24h",
                    timestamp=base_time + timedelta(days=day),
                    source="test",
                    confidence=0.75,
                    data_quality_status="verified",
                )
            )
        t.historical_observations = obs
        t.social_metrics = []
        titles.append(t)

    X, y, times = engine.build_historical_training_dataset(titles, horizon_days=7)
    assert len(X) >= 10
    assert times == sorted(times)  # Strictly chronological, no leakage

    summary = engine.train_and_evaluate(X, y)
    assert summary["trained"] is True
    assert summary["selected_algorithm"] in ("ridge", "random_forest")
    assert "ridge" in summary["evaluation_summary"]
    assert "random_forest" in summary["evaluation_summary"]
    assert (tmp_path / "popularity_forecaster.joblib").exists()
    assert (tmp_path / "model_metadata.json").exists()

    # Reload from persisted disk artifact
    reloaded = PredictionEngine(models_dir=tmp_path)
    assert reloaded.is_trained is True
    pred = reloaded.predict_7d(titles[0], titles[0].historical_observations, [])
    assert pred["forecast_status"] == "ml_trained"
    assert 0.0 <= pred["predicted_score"] <= 100.0
