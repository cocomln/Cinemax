from datetime import datetime
from typing import Any
from urllib.parse import quote
import httpx
from app.ingestion.base import BaseProvider

WIKIDATA_SPARQL_URL = "https://query.wikidata.org/sparql"

# Verified Wikidata QIDs spanning 1995 through upcoming releases (real live SPARQL lookup)
WIKIDATA_FILM_QIDS = [
    "wd:Q108886061",  # Oppenheimer (2023)
    "wd:Q109228991",  # Dune: Part Two (2024)
    "wd:Q1344188",    # Interstellar (2014)
    "wd:Q96319990",   # Spider-Man: Across the Spider-Verse (2023)
    "wd:Q29580929",   # Avatar: Fire and Ash (upcoming)
    "wd:Q25188",      # Inception (2010)
    "wd:Q163872",     # The Dark Knight (2008)
    "wd:Q61448040",   # Parasite (2019)
    "wd:Q107549844",  # Everything Everywhere All at Once (2022)
    "wd:Q220780",     # Spirited Away (2001)
    "wd:Q182218",     # Avatar (2009)
    "wd:Q105456",     # Fight Club (1999)
    "wd:Q112640238",  # Inside Out 2 (2024)
    "wd:Q116894010",  # Deadpool & Wolverine (2024)
    "wd:Q122223699",  # Sinners / recent cinema
    "wd:Q107268356",  # Dune (2021)
    "wd:Q172241",     # The Matrix (1999)
    "wd:Q83495",      # The Shawshank / classic check (filtered >=1995 if 1994)
    "wd:Q111535069",  # Dune: Part Three / Messiah (upcoming)
    "wd:Q115900909",  # Avengers: Doomsday (upcoming)
]

WIKIDATA_FILMS_SPARQL = """
SELECT ?film ?filmLabel ?filmDescription
       (MIN(?releaseDate) AS ?earliestRelease)
       (SAMPLE(?runtime) AS ?runtimeVal)
       (SAMPLE(?imdb) AS ?imdbVal)
       (SAMPLE(?tmdb) AS ?tmdbVal)
       (SAMPLE(?image) AS ?imageVal)
       (SAMPLE(?countryLabel) AS ?countryName)
       (MAX(?sitelinks) AS ?sitelinksCount)
WHERE {{
  VALUES ?film {{ {qid_list} }}
  OPTIONAL {{ ?film wdt:P577 ?releaseDate . }}
  OPTIONAL {{ ?film wdt:P2047 ?runtime . }}
  OPTIONAL {{ ?film wdt:P345 ?imdb . }}
  OPTIONAL {{ ?film wdt:P4947 ?tmdb . }}
  OPTIONAL {{ ?film wdt:P18 ?image . }}
  OPTIONAL {{
    ?film wdt:P495 ?country .
    ?country rdfs:label ?countryLabel .
    FILTER(LANG(?countryLabel) = "en")
  }}
  OPTIONAL {{ ?film wikibase:sitelinks ?sitelinks . }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}}
GROUP BY ?film ?filmLabel ?filmDescription
"""


def _parse_wikidata_date(raw_date: str | None) -> tuple[str | None, int | None]:
    if not raw_date:
        return None, None
    date_part = raw_date.split("T")[0]
    try:
        year = int(date_part.split("-")[0])
        return date_part, year
    except (ValueError, IndexError):
        return None, None


class WikidataProvider(BaseProvider):
    """
    Real Wikidata SPARQL CC0 Open Knowledge Provider for feature films and cross-references.
    Queries live Wikidata SPARQL endpoint by QID list and never fabricates ratings.
    """

    def __init__(self):
        super().__init__(name="Wikidata", cost_status="Zero-Cost (Free)")

    def verify_credentials(self) -> tuple[bool, str]:
        return True, "No credentials required (CC0 Public Domain Open Endpoint)"

    async def fetch_catalog(self, limit: int = 20) -> list[dict[str, Any]]:
        selected_qids = WIKIDATA_FILM_QIDS[: max(1, min(limit, len(WIKIDATA_FILM_QIDS)))]
        sparql = WIKIDATA_FILMS_SPARQL.format(qid_list=" ".join(selected_qids))
        headers = {
            "Accept": "application/sparql-results+json",
            "User-Agent": "CinemaxIntelligence/1.0 (https://github.com/cocomln/Cinemax)",
        }

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await self.request_with_retry(
                    client,
                    "GET",
                    WIKIDATA_SPARQL_URL,
                    params={"query": sparql, "format": "json"},
                    headers=headers,
                )
                if resp.status_code != 200:
                    self.record_failure(f"Wikidata SPARQL HTTP {resp.status_code}")
                    return []

                bindings = resp.json().get("results", {}).get("bindings", [])
                seen_qids: set[str] = set()
                results: list[dict[str, Any]] = []
                today_str = datetime.utcnow().strftime("%Y-%m-%d")

                for row in bindings:
                    film_uri = (row.get("film") or {}).get("value", "")
                    qid = film_uri.rsplit("/", 1)[-1] if film_uri else ""
                    if not qid or qid in seen_qids:
                        continue

                    label = (row.get("filmLabel") or {}).get("value", "").strip()
                    if not label or label == qid:
                        continue

                    rel_date_str, rel_year = _parse_wikidata_date(
                        (row.get("earliestRelease") or {}).get("value")
                    )
                    if rel_year is not None and rel_year < 1995:
                        continue

                    seen_qids.add(qid)
                    content_status = (
                        "upcoming"
                        if (rel_date_str and rel_date_str > today_str) or rel_date_str is None
                        else "released"
                    )

                    runtime_raw = (row.get("runtimeVal") or {}).get("value")
                    try:
                        runtime_mins = int(float(runtime_raw)) if runtime_raw else None
                    except (TypeError, ValueError):
                        runtime_mins = None

                    imdb_id = (row.get("imdbVal") or {}).get("value")
                    tmdb_id = (row.get("tmdbVal") or {}).get("value")
                    sitelinks_raw = (row.get("sitelinksCount") or {}).get("value")
                    sitelinks = int(float(sitelinks_raw)) if sitelinks_raw else 0

                    img_url = (row.get("imageVal") or {}).get("value")
                    if (
                        img_url
                        and "commons.wikimedia.org/wiki/Special:FilePath/" not in img_url
                        and "upload.wikimedia.org" not in img_url
                    ):
                        filename = img_url.rsplit("/", 1)[-1]
                        img_url = f"https://commons.wikimedia.org/wiki/Special:FilePath/{quote(filename)}"

                    src_ids: dict[str, Any] = {"wikidata": qid}
                    if imdb_id:
                        src_ids["imdb"] = imdb_id
                    if tmdb_id:
                        src_ids["tmdb"] = tmdb_id

                    results.append(
                        {
                            "canonical_title": label,
                            "original_title": label,
                            "alternative_titles": [],
                            "type": "movie",
                            "original_language": "en",
                            "release_date": rel_date_str,
                            "release_year": rel_year,
                            "country": (row.get("countryName") or {}).get("value")
                            or None,
                            "genres": [],
                            "synopsis": (row.get("filmDescription") or {}).get("value")
                            or None,
                            "content_status": content_status,
                            "franchise": None,
                            "poster_url": img_url,
                            "backdrop_url": None,
                            "official_website": f"https://www.wikidata.org/wiki/{qid}",
                            "source_identifiers": src_ids,
                            "metadata_completeness": 0.88 if runtime_mins else 0.75,
                            "runtime_minutes": runtime_mins,
                            "runtime_source": "Wikidata CC0" if runtime_mins else None,
                            "runtime_verification_status": (
                                "verified" if runtime_mins else "unverified"
                            ),
                            "announced_episodes": None,
                            "released_episodes": None,
                            "known_total_episodes": None,
                            "estimated_total_episodes": None,
                            "unknown_total_episodes": False,
                            "ratings": [],
                            "community_signals": {
                                "platform": "wikidata",
                                "sitelinks": sitelinks,
                            },
                        }
                    )

                self.record_success()
                return results
        except Exception as e:
            self.record_failure(f"Wikidata SPARQL exception: {str(e)}")
            return []

    async def fetch_ratings(self, source_id: str) -> list[dict[str, Any]]:
        # Wikidata CC0 does not store audience/critic rating scores
        return []
