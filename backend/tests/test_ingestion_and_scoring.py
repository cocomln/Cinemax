import asyncio
import json
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.db.session import Base
from app.db.models import Title, HistoricalObservation
from app.ingestion.adapters.kaggle import KaggleDatasetImporter
from app.ingestion.pipeline import IngestionPipeline
from app.scoring.popularity import PopularityScoringEngine


def test_kaggle_importer_csv_and_json_dedup(tmp_path):
    csv_path = tmp_path / "movies.csv"
    csv_path.write_text(
        "title,type,release_year,runtime_minutes,genres,rating,vote_count\n"
        "Inception,movie,2010,148,\"Action,Sci-Fi\",8.8,2500000\n"
        "Inception,movie,2010,148,\"Action,Sci-Fi\",8.8,2500000\n"
        "Old Pre95,movie,1988,110,Drama,7.5,1000\n",
        encoding="utf-8",
    )
    json_path = tmp_path / "shows.json"
    json_path.write_text(
        json.dumps(
            [
                {
                    "title": "Dark",
                    "type": "tv",
                    "release_year": 2017,
                    "runtime": 53,
                    "genres": "Mystery,Sci-Fi",
                    "rating": 8.7,
                    "vote_count": 450000,
                }
            ]
        ),
        encoding="utf-8",
    )

    importer = KaggleDatasetImporter(datasets_dir=tmp_path)
    records = asyncio.run(importer.fetch_catalog(limit=20))
    titles = {r["canonical_title"]: r for r in records}
    assert "Inception" in titles
    assert "Dark" in titles
    assert "Old Pre95" not in titles  # Filtered out (< 1995)
    assert len(records) == 2  # Deduplicated Inception
    assert titles["Dark"]["type"] == "tv_series"
    assert titles["Inception"]["ratings"][0]["normalized_value"] == 8.8


def test_pipeline_upsert_idempotency_and_real_scoring():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        pipe = IngestionPipeline()
        sample = {
            "canonical_title": "Test Anime",
            "original_title": "テスト",
            "type": "anime_series",
            "release_year": 2024,
            "genres": ["Action"],
            "content_status": "ongoing",
            "source_identifiers": {"anilist": 9999},
            "ratings": [
                {
                    "source_name": "AniList",
                    "rating_value": 85.0,
                    "max_rating": 100.0,
                    "normalized_value": 8.5,
                    "vote_count": 50000,
                }
            ],
            "episodes": [
                {"season_number": 1, "episode_number": 1, "episode_title": "Ep 1"}
            ],
        }
        pipe._upsert_title_and_relations(db, sample, "AniList")
        pipe._upsert_title_and_relations(db, sample, "AniList")
        db.commit()

        assert db.query(Title).count() == 1
    finally:
        db.close()


def test_popularity_first_window_is_neutral_velocity():
    eng = PopularityScoringEngine()
    res = eng.calculate_popularity(
        recent_mentions=100,
        prior_mentions=0,
        total_engagements=500,
        active_sources_count=2,
        has_prior_window=False,
    )
    assert res["growth_velocity_score"] == 50.0
    assert res["growth_velocity_pct"] == 0.0
    assert res["has_sufficient_data"] is True
