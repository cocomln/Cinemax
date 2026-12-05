import asyncio
import re
from datetime import datetime
from typing import Any
import httpx
from app.ingestion.base import BaseProvider

TVMAZE_BASE_URL = "https://api.tvmaze.com"

TV_CURATED_SEEDS = [
    "Breaking Bad",
    "Game of Thrones",
    "Stranger Things",
    "Succession",
    "The Last of Us",
    "Severance",
    "Shogun",
    "Fallout",
    "House of the Dragon",
    "Chernobyl",
    "Better Call Saul",
    "The Bear",
    "Fargo",
    "The Boys",
    "Westworld",
    "True Detective",
    "The Sopranos",
    "The Wire",
    "Andor",
    "Dune: Prophecy",
]

LANGUAGE_MAP = {
    "english": "en",
    "japanese": "ja",
    "korean": "ko",
    "spanish": "es",
    "french": "fr",
    "german": "de",
    "italian": "it",
    "portuguese": "pt",
    "hindi": "hi",
    "mandarin": "zh",
    "chinese": "zh",
}


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    return re.sub(r"<[^>]+>", "", raw).strip()


def _map_language(lang_name: str | None) -> str:
    if not lang_name:
        return "en"
    key = lang_name.strip().lower()
    return LANGUAGE_MAP.get(key, key[:2] or "en")


class TVmazeProvider(BaseProvider):
    """
    Real TVmaze REST API client for television metadata, seasons, and episodes.
    Licensed under Creative Commons BY-SA 4.0 via TVmaze API. No API key needed.
    """

    def __init__(self):
        super().__init__(name="TVmaze", cost_status="Zero-Cost (Free)")

    def verify_credentials(self) -> tuple[bool, str]:
        return True, "No credentials required (Open Public REST API)"

    def _parse_show(self, show: dict[str, Any]) -> dict[str, Any] | None:
        premiered = show.get("premiered")
        release_year = int(premiered.split("-")[0]) if premiered else None

        # Filter to 1995 or newer as per coverage policy (keep TBA upcoming shows)
        if release_year and release_year < 1995:
            return None

        status_raw = (show.get("status") or "").lower()
        if status_raw == "ended":
            content_status = "completed"
        elif status_raw == "running":
            content_status = "ongoing"
        elif status_raw in ("to be determined", "in development"):
            content_status = "upcoming"
        else:
            content_status = "released"

        embedded_episodes = (show.get("_embedded") or {}).get("episodes") or []
        parsed_episodes = []
        released_count = 0
        today_str = datetime.utcnow().strftime("%Y-%m-%d")

        for ep in embedded_episodes:
            parsed_episodes.append(
                {
                    "season_number": ep.get("season"),
                    "episode_number": ep.get("number") or 1,
                    "episode_title": ep.get("name"),
                    "release_date": ep.get("airdate"),
                    "runtime_minutes": ep.get("runtime"),
                    "is_special": ep.get("type") != "regular",
                    "source": "TVmaze",
                    "source_identifier": str(ep.get("id")),
                }
            )
            if ep.get("airdate") and ep.get("airdate") <= today_str:
                released_count += 1

        total_eps = len(embedded_episodes) if embedded_episodes else None
        is_unknown_eps = total_eps is None or (
            content_status == "ongoing" and total_eps == 0
        )

        rating_val = (show.get("rating") or {}).get("average")
        ratings = []
        if rating_val is not None:
            ratings.append(
                {
                    "source_name": "TVmaze",
                    "rating_value": float(rating_val),
                    "max_rating": 10.0,
                    "normalized_value": float(rating_val),
                    "vote_count": None,
                    "rating_type": "audience",
                    "source_url": show.get("url"),
                    "source_identifier": str(show.get("id")),
                    "collected_at": datetime.utcnow(),
                }
            )

        network = (show.get("network") or {}).get("name") or (
            show.get("webChannel") or {}
        ).get("name")
        image = show.get("image") or {}
        runtime = show.get("averageRuntime") or show.get("runtime")
        country = (
            ((show.get("network") or {}).get("country") or {}).get("name")
            or ((show.get("webChannel") or {}).get("country") or {}).get("name")
            or "United States"
        )

        externals = show.get("externals") or {}
        src_ids: dict[str, Any] = {"tvmaze": show.get("id")}
        if externals.get("imdb"):
            src_ids["imdb"] = externals["imdb"]

        return {
            "canonical_title": show.get("name") or "Untitled Series",
            "original_title": show.get("name"),
            "alternative_titles": [],
            "type": "tv_series",
            "original_language": _map_language(show.get("language")),
            "release_date": premiered,
            "release_year": release_year,
            "country": country,
            "genres": show.get("genres") or [],
            "synopsis": _strip_html(show.get("summary")),
            "content_status": content_status,
            "franchise": network,
            "poster_url": image.get("original") or image.get("medium"),
            "backdrop_url": None,
            "official_website": show.get("officialSite") or show.get("url"),
            "source_identifiers": src_ids,
            "metadata_completeness": 0.88,
            "runtime_minutes": runtime,
            "runtime_source": "TVmaze" if runtime else None,
            "runtime_verification_status": "verified" if runtime else "unverified",
            "announced_episodes": total_eps if content_status == "upcoming" else None,
            "released_episodes": released_count if released_count > 0 else total_eps,
            "known_total_episodes": total_eps if content_status == "completed" else None,
            "estimated_total_episodes": total_eps if content_status == "ongoing" else None,
            "unknown_total_episodes": is_unknown_eps,
            "ratings": ratings,
            "episodes": parsed_episodes,
            "community_signals": {
                "platform": "tvmaze",
                "weight": int(show.get("weight") or 0),
            },
        }

    async def fetch_catalog(self, limit: int = 25) -> list[dict[str, Any]]:
        titles: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        headers = {
            "User-Agent": "Cinemax/1.0 (Zero-Cost Educational Platform)"
        }
        last_err: str | None = None

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                # 1. Curated high-interest shows
                for show_name in TV_CURATED_SEEDS[:limit]:
                    try:
                        resp = await self.request_with_retry(
                            client,
                            "GET",
                            f"{TVMAZE_BASE_URL}/singlesearch/shows",
                            params={"q": show_name, "embed": "episodes"},
                            headers=headers,
                        )
                        if resp.status_code != 200:
                            last_err = f"TVmaze HTTP {resp.status_code}"
                            continue
                        show = resp.json()
                        sid = show.get("id")
                        if sid in seen_ids:
                            continue
                        parsed = self._parse_show(show)
                        if parsed:
                            seen_ids.add(sid)
                            titles.append(parsed)
                        await asyncio.sleep(0.15)
                    except Exception as show_exc:
                        last_err = str(show_exc)
                        continue

                # 2. Enrich with today's TVmaze schedule if capacity remains
                if len(titles) < limit:
                    try:
                        sched_resp = await self.request_with_retry(
                            client,
                            "GET",
                            f"{TVMAZE_BASE_URL}/schedule",
                            params={"country": "US"},
                            headers=headers,
                        )
                        if sched_resp.status_code == 200:
                            for entry in sched_resp.json():
                                if len(titles) >= limit:
                                    break
                                show = entry.get("show") or {}
                                sid = show.get("id")
                                if not sid or sid in seen_ids:
                                    continue
                                parsed = self._parse_show(show)
                                if parsed:
                                    seen_ids.add(sid)
                                    titles.append(parsed)
                        elif last_err is None:
                            last_err = f"TVmaze schedule HTTP {sched_resp.status_code}"
                    except Exception as sched_exc:
                        if last_err is None:
                            last_err = str(sched_exc)

                if not titles and last_err:
                    self.record_failure(last_err)
                else:
                    self.record_success()
                return titles
        except Exception as e:
            self.record_failure(f"TVmaze error: {str(e)}")
            return titles

    async def fetch_ratings(self, source_id: str) -> list[dict[str, Any]]:
        headers = {"User-Agent": "Cinemax/1.0 (Zero-Cost Educational Platform)"}
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await self.request_with_retry(
                    client,
                    "GET",
                    f"{TVMAZE_BASE_URL}/shows/{source_id}",
                    headers=headers,
                )
                if resp.status_code != 200:
                    return []
                show = resp.json()
                rating_val = (show.get("rating") or {}).get("average")
                if rating_val is None:
                    return []
                return [
                    {
                        "source_name": "TVmaze",
                        "rating_value": float(rating_val),
                        "max_rating": 10.0,
                        "normalized_value": float(rating_val),
                        "vote_count": None,
                        "rating_type": "audience",
                        "source_url": show.get("url"),
                        "source_identifier": str(show.get("id")),
                        "collected_at": datetime.utcnow(),
                    }
                ]
        except Exception:
            return []
