import asyncio
from datetime import datetime
from typing import Any
import httpx
from app.ingestion.base import BaseProvider

ANILIST_GRAPHQL_URL = "https://graphql.anilist.co"

ANILIST_CATALOG_QUERY = """
query ($page: Int, $perPage: Int) {
  Page(page: $page, perPage: $perPage) {
    pageInfo {
      hasNextPage
    }
    media(type: ANIME, sort: POPULARITY_DESC, startDate_greater: 19950101) {
      id
      title {
        romaji
        english
        native
      }
      synonyms
      format
      status
      episodes
      nextAiringEpisode {
        episode
        airingAt
      }
      duration
      genres
      description(asHtml: false)
      startDate {
        year
        month
        day
      }
      averageScore
      popularity
      favourites
      trending
      coverImage {
        large
      }
      bannerImage
      siteUrl
    }
  }
}
"""

ANILIST_MEDIA_RATINGS_QUERY = """
query ($id: Int) {
  Media(id: $id, type: ANIME) {
    id
    averageScore
    popularity
    favourites
    siteUrl
  }
}
"""


class AniListProvider(BaseProvider):
    """
    Real AniList GraphQL API client.
    Free, legal, open public anime metadata and audience ratings.
    """

    def __init__(self):
        super().__init__(name="AniList", cost_status="Zero-Cost (Free)")

    def verify_credentials(self) -> tuple[bool, str]:
        return True, "No credentials required (Open Public GraphQL API)"

    async def fetch_catalog(self, limit: int = 50) -> list[dict[str, Any]]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Cinemax/1.0 (Zero-Cost Educational Entertainment Platform)",
        }

        titles: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        page = 1

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                while len(titles) < limit:
                    per_page = min(50, limit - len(titles))
                    resp = await self.request_with_retry(
                        client,
                        "POST",
                        ANILIST_GRAPHQL_URL,
                        json_body={
                            "query": ANILIST_CATALOG_QUERY,
                            "variables": {"page": page, "perPage": per_page},
                        },
                        headers=headers,
                    )
                    if resp.status_code != 200:
                        self.record_failure(f"AniList API error HTTP {resp.status_code}")
                        return titles

                    page_obj = resp.json().get("data", {}).get("Page", {})
                    data = page_obj.get("media", [])
                    if not data:
                        break

                    for item in data:
                        media_id = item.get("id")
                        if media_id in seen_ids:
                            continue
                        seen_ids.add(media_id)

                        fmt = (item.get("format") or "").upper()
                        if fmt == "MOVIE":
                            t_type = "anime_film"
                        elif fmt == "OVA":
                            t_type = "ova"
                        elif fmt == "ONA":
                            t_type = "ona"
                        elif fmt == "SPECIAL":
                            t_type = "special"
                        else:
                            t_type = "anime_series"

                        status_map = {
                            "FINISHED": "completed",
                            "RELEASING": "ongoing",
                            "NOT_YET_RELEASED": "upcoming",
                            "CANCELLED": "canceled",
                        }
                        content_status = status_map.get(item.get("status"), "released")

                        start_date = item.get("startDate") or {}
                        y = start_date.get("year")
                        m = start_date.get("month")
                        d = start_date.get("day")
                        release_date_str = (
                            f"{y:04d}-{m:02d}-{d:02d}"
                            if y and m and d
                            else (f"{y:04d}" if y else None)
                        )

                        canonical = (
                            (item.get("title") or {}).get("english")
                            or (item.get("title") or {}).get("romaji")
                            or "Untitled Anime"
                        )
                        original = (item.get("title") or {}).get("native") or (
                            item.get("title") or {}
                        ).get("romaji")
                        synonyms = item.get("synonyms") or []

                        episodes_raw = item.get("episodes")
                        next_ep = (item.get("nextAiringEpisode") or {}).get("episode")
                        has_unknown_episodes = episodes_raw is None

                        if content_status in ("completed", "released"):
                            released_eps = episodes_raw
                            announced_eps = None
                        elif content_status == "ongoing":
                            released_eps = (
                                max(0, int(next_ep) - 1) if next_ep else None
                            )
                            announced_eps = episodes_raw
                        elif content_status == "upcoming":
                            released_eps = 0 if episodes_raw else None
                            announced_eps = episodes_raw
                        else:
                            released_eps = None
                            announced_eps = None

                        avg_score = item.get("averageScore")
                        ratings = []
                        if avg_score is not None:
                            ratings.append(
                                {
                                    "source_name": "AniList",
                                    "rating_value": float(avg_score),
                                    "max_rating": 100.0,
                                    "normalized_value": round(float(avg_score) / 10.0, 2),
                                    "vote_count": item.get("favourites")
                                    or item.get("popularity"),
                                    "rating_type": "audience",
                                    "source_url": item.get("siteUrl"),
                                    "source_identifier": str(media_id),
                                    "collected_at": datetime.utcnow(),
                                }
                            )

                        desc = item.get("description") or ""
                        clean_desc = (
                            desc.replace("<br>", "\n")
                            .replace("<i>", "")
                            .replace("</i>", "")
                        )

                        titles.append(
                            {
                                "canonical_title": canonical,
                                "original_title": original,
                                "alternative_titles": synonyms,
                                "type": t_type,
                                "original_language": "ja",
                                "release_date": release_date_str,
                                "release_year": y,
                                "country": "Japan",
                                "genres": item.get("genres") or [],
                                "synopsis": clean_desc,
                                "content_status": content_status,
                                "franchise": None,
                                "poster_url": (item.get("coverImage") or {}).get(
                                    "large"
                                ),
                                "backdrop_url": item.get("bannerImage"),
                                "official_website": item.get("siteUrl"),
                                "source_identifiers": {"anilist": media_id},
                                "metadata_completeness": 0.90,
                                "runtime_minutes": item.get("duration"),
                                "runtime_source": "AniList" if item.get("duration") else None,
                                "runtime_verification_status": (
                                    "verified" if item.get("duration") else "unverified"
                                ),
                                "announced_episodes": announced_eps,
                                "released_episodes": released_eps,
                                "known_total_episodes": (
                                    episodes_raw if not has_unknown_episodes else None
                                ),
                                "estimated_total_episodes": None,
                                "unknown_total_episodes": has_unknown_episodes,
                                "ratings": ratings,
                                "community_signals": {
                                    "platform": "anilist",
                                    "post_count": int(item.get("trending") or 0),
                                    "engagement_count": int(
                                        item.get("favourites") or 0
                                    ),
                                    "member_count": int(item.get("popularity") or 0),
                                },
                            }
                        )

                    has_next = (page_obj.get("pageInfo") or {}).get("hasNextPage")
                    if not has_next or len(titles) >= limit:
                        break
                    page += 1
                    await asyncio.sleep(0.35)

            self.record_success()
            return titles
        except Exception as e:
            self.record_failure(f"AniList exception: {str(e)}")
            return titles

    async def fetch_ratings(self, source_id: str) -> list[dict[str, Any]]:
        try:
            media_id = int(source_id)
        except (TypeError, ValueError):
            return []

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Cinemax/1.0 (Zero-Cost Educational Entertainment Platform)",
        }
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await self.request_with_retry(
                    client,
                    "POST",
                    ANILIST_GRAPHQL_URL,
                    json_body={
                        "query": ANILIST_MEDIA_RATINGS_QUERY,
                        "variables": {"id": media_id},
                    },
                    headers=headers,
                )
                if resp.status_code != 200:
                    return []
                media = (resp.json().get("data") or {}).get("Media")
                if not media or media.get("averageScore") is None:
                    return []
                score = float(media["averageScore"])
                return [
                    {
                        "source_name": "AniList",
                        "rating_value": score,
                        "max_rating": 100.0,
                        "normalized_value": round(score / 10.0, 2),
                        "vote_count": media.get("favourites")
                        or media.get("popularity"),
                        "rating_type": "audience",
                        "source_url": media.get("siteUrl"),
                        "source_identifier": str(media_id),
                        "collected_at": datetime.utcnow(),
                    }
                ]
        except Exception:
            return []
