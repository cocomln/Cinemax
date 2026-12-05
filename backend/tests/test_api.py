import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from main import app
from app.db.session import Base, get_db
from app.db.init_db import init_db
from app.db.models import Title


@pytest.fixture(scope="module")
def client():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    init_db(target_engine=engine, session_factory=TestingSessionLocal)

    # Seed one real test title to verify title detail, filtering, predictions & arena APIs
    seed_db = TestingSessionLocal()
    title = Title(
        canonical_title="API Test Odyssey",
        type="anime_series",
        release_year=2024,
        genres_json='["Sci-Fi", "Drama"]',
        content_status="ongoing",
        current_popularity_score=72.5,
        popularity_growth_velocity=12.0,
        popularity_source_coverage=0.5,
        source_identifiers_json='{"anilist": 12345}',
    )
    seed_db.add(title)
    seed_db.commit()
    seed_db.close()

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def test_health_endpoint(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["service"] == "Cinemax"


def test_source_registry_endpoint(client):
    response = client.get("/api/sources")
    assert response.status_code == 200
    sources = response.json()
    assert len(sources) >= 5
    provider_names = [s["provider_name"] for s in sources]
    assert "AniList" in provider_names
    assert "TVmaze" in provider_names
    assert "Wikidata" in provider_names


def test_titles_and_detail_endpoints(client):
    response = client.get("/api/titles?type=anime&sort_by=rating")
    assert response.status_code == 200
    titles = response.json()
    assert len(titles) == 1
    assert titles[0]["canonical_title"] == "API Test Odyssey"

    detail = client.get(f"/api/titles/{titles[0]['id']}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["canonical_title"] == "API Test Odyssey"
    assert "popularity_breakdown" in body


def test_refresh_status_endpoint(client):
    response = client.get("/api/refresh/status")
    assert response.status_code == 200
    data = response.json()
    assert "12:00 AM IST" in data["message"]
    assert data["total_titles"] == 1
    assert "total_episodes" in data
    assert "total_ratings" in data


def test_arena_api_submission_and_duplicate_rejection(client):
    titles = client.get("/api/titles").json()
    tid = titles[0]["id"]

    r1 = client.post(
        "/api/arena/predict",
        json={
            "title_id": tid,
            "predicted_score": 78.0,
            "user_session_id": "test_user_api",
            "horizon_days": 7,
        },
    )
    assert r1.status_code == 200
    assert r1.json()["is_locked"] is True

    # Duplicate active prediction returns 409 Conflict
    r2 = client.post(
        "/api/arena/predict",
        json={
            "title_id": tid,
            "predicted_score": 81.0,
            "user_session_id": "test_user_api",
            "horizon_days": 7,
        },
    )
    assert r2.status_code == 409

    guesses = client.get("/api/arena/guesses?user_session_id=test_user_api")
    assert guesses.status_code == 200
    assert len(guesses.json()) == 1

    lb = client.get("/api/arena/leaderboard")
    assert lb.status_code == 200
    assert isinstance(lb.json(), list)
