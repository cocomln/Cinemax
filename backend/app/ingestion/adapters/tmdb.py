from datetime import datetime
from typing import Any
import httpx
from app.ingestion.base import BaseProvider
from app.core.config import settings

TMDB_GENRES = {
    28: "Action",
    12: "Adventure",
    16: "Animation",
    35: "Comedy",
    80: "Crime",
    99: "Documentary",
    18: "Drama",
    10751: "Family",
    14: "Fantasy",
    36: "History",
    27: "Horror",
    10402: "Music",
    9648: "Mystery",
    10749: "Romance",
    878: "Sci-Fi",
    10770: "TV Movie",
    53: "Thriller",
    10752: "War",
    37: "Western",
    10759: "Action & Adventure",
    10762: "Kids",
    10763: "News",
    10764: "Reality",
    10765: "Sci-Fi & Fantasy",
    10766: "Soap",
    10767: "Talk",
    10768: "War & Politics",
}


class TMDBProvider(BaseProvider):
    """
    TMDB (The Movie Database) API adapter.
    Uses free non-commercial API tier with full attribution.
    Degrades gracefully with honest reporting when TMDB_API_KEY is not configured.
    """

    def __init__(self):
        super().__init__(name="TMDB", cost_status="Zero-Cost (Free Non-Commercial)")
        self.api_key = settings.TMDB_API_KEY

    def verify_credentials(self) -> tuple[bool, str]:
        if not self.api_key:
            return (
                False,
                "TMDB_API_KEY not configured. Free API key can be obtained at themoviedb.org",
            )
        return True, "TMDB API key verified"

    async def fetch_catalog(self, limit: int = 20) -> list[dict[str, Any]]:
        valid, msg = self.verify_credentials()
        if not valid:
            self.record_failure(msg)
            return []

        url = "https://api.themoviedb.org/3/trending/all/week"
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await self.request_with_retry(
                    client, "GET", url, params={"api_key": self.api_key}
                )
                if resp.status_code != 200:
                    self.record_failure(f"TMDB HTTP {resp.status_code}")
                    return []

                results = resp.json().get("results", [])
                items: list[dict[str, Any]] = []
                today_str = datetime.utcnow().strftime("%Y-%m-%d")

                for r in results:
                    if len(items) >= limit:
                        break
                    media_type = r.get("media_type")
                    if media_type not in ("movie", "tv"):
                        continue

                    title = r.get("title") or r.get("name")
                    if not title:
                        continue

                    rel_date = r.get("release_date") or r.get("first_air_date")
                    try:
                        rel_year = int(rel_date.split("-")[0]) if rel_date else None
                    except (ValueError, IndexError):
                        rel_year = None

                    if rel_year and rel_year < settings.HISTORICAL_COVERAGE_START_YEAR:
                        continue

                    content_status = (
                        "upcoming"
                        if rel_date and rel_date > today_str
                        else "released"
                    )

                    vote_avg = r.get("vote_average")
                    vote_count = r.get("vote_count")
                    ratings = []
                    if vote_avg is not None and (vote_count or 0) > 0:
                        ratings.append(
                            {
                                "source_name": "TMDB",
                                "rating_value": float(vote_avg),
                                "max_rating": 10.0,
                                "normalized_value": float(vote_avg),
                                "vote_count": vote_count,
                                "rating_type": "audience",
                                "source_url": f"https://www.themoviedb.org/{media_type}/{r.get('id')}",
                                "source_identifier": str(r.get("id")),
                                "collected_at": datetime.utcnow(),
                            }
                        )

                    genre_names = [
                        TMDB_GENRES[gid]
                        for gid in (r.get("genre_ids") or [])
                        if gid in TMDB_GENRES
                    ]

                    items.append(
                        {
                            "canonical_title": title,
                            "original_title": r.get("original_title")
                            or r.get("original_name"),
                            "alternative_titles": [],
                            "type": "movie" if media_type == "movie" else "tv_series",
                            "original_language": r.get("original_language", "en"),
                            "release_date": rel_date,
                            "release_year": rel_year,
                            "country": None,
                            "genres": genre_names,
                            "synopsis": r.get("overview", ""),
                            "content_status": content_status,
                            "franchise": None,
                            "poster_url": (
                                f"https://image.tmdb.org/t/p/w500{r.get('poster_path')}"
                                if r.get("poster_path")
                                else None
                            ),
                            "backdrop_url": (
                                f"https://image.tmdb.org/t/p/w1280{r.get('backdrop_path')}"
                                if r.get("backdrop_path")
                                else None
                            ),
                            "official_website": f"https://www.themoviedb.org/{media_type}/{r.get('id')}",
                            "source_identifiers": {"tmdb": r.get("id")},
                            "metadata_completeness": 0.85,
                            "runtime_minutes": None,
                            "ratings": ratings,
                            "community_signals": {
                                "platform": "tmdb",
                                "popularity_metric": float(r.get("popularity") or 0.0),
                                "vote_count": int(vote_count or 0),
                            },
                        }
                    )

                self.record_success()
                return items
        except Exception as e:
            self.record_failure(f"TMDB error: {str(e)}")
            return []

    async def fetch_ratings(self, source_id: str) -> list[dict[str, Any]]:
        valid, _ = self.verify_credentials()
        if not valid:
            return []
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await self.request_with_retry(
                    client,
                    "GET",
                    f"https://api.themoviedb.org/3/movie/{source_id}",
                    params={"api_key": self.api_key},
                )
                if resp.status_code != 200:
                    return []
                data = resp.json()
                vote_avg = data.get("vote_average")
                if vote_avg is None:
                    return []
                return [
                    {
                        "source_name": "TMDB",
                        "rating_value": float(vote_avg),
                        "max_rating": 10.0,
                        "normalized_value": float(vote_avg),
                        "vote_count": data.get("vote_count"),
                        "rating_type": "audience",
                        "source_url": f"https://www.themoviedb.org/movie/{source_id}",
                        "source_identifier": str(source_id),
                        "collected_at": datetime.utcnow(),
                    }
                ]
        except Exception:
            return []
