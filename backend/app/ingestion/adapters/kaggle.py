import json
from pathlib import Path
from datetime import datetime
from typing import Any
from app.ingestion.base import BaseProvider
from app.core.config import settings

try:
    import pandas as pd
    HAS_PANDAS = True
except ImportError:
    pd = None  # type: ignore
    HAS_PANDAS = False


def _is_na(val: Any) -> bool:
    if val is None:
        return True
    if HAS_PANDAS:
        return bool(pd.isna(val))
    return val != val  # NaN check for float


def _safe_str(val: Any) -> str | None:
    if _is_na(val):
        return None
    s = str(val).strip()
    return s or None


def _safe_int(val: Any) -> int | None:
    if _is_na(val):
        return None
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return None


def _safe_float(val: Any) -> float | None:
    if _is_na(val):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


class KaggleDatasetImporter(BaseProvider):
    """
    Importer for Kaggle entertainment datasets (CSV, JSON, Parquet).
    Records provenance metadata, publisher attribution, license, and handles schema mapping.
    """

    def __init__(self, datasets_dir: Path | None = None):
        super().__init__(name="Kaggle Dataset Importer", cost_status="Zero-Cost (Free)")
        self.datasets_dir = datasets_dir or (settings.DATA_DIR / "kaggle")
        try:
            self.datasets_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self.catalog_registry_file = self.datasets_dir / "dataset_manifest.json"

    def verify_credentials(self) -> tuple[bool, str]:
        kaggle_json = Path.home() / ".kaggle" / "kaggle.json"
        if kaggle_json.exists():
            return True, "Kaggle CLI credentials configured (~/.kaggle/kaggle.json)"
        return True, "Local dataset file import mode active (No credentials needed for local files)"

    def register_dataset_metadata(
        self,
        dataset_name: str,
        original_url: str,
        publisher: str,
        license_name: str,
        coverage_description: str,
        attribution: str,
        known_limitations: str,
    ):
        """Record dataset provenance metadata in manifest."""
        manifest = {}
        if self.catalog_registry_file.exists():
            try:
                with open(self.catalog_registry_file, "r", encoding="utf-8") as f:
                    manifest = json.load(f)
            except Exception:
                manifest = {}

        manifest[dataset_name] = {
            "dataset_name": dataset_name,
            "original_url": original_url,
            "publisher": publisher,
            "license": license_name,
            "retrieval_timestamp": datetime.utcnow().isoformat(),
            "data_coverage": coverage_description,
            "attribution": attribution,
            "known_limitations": known_limitations,
            "last_successful_import": datetime.utcnow().isoformat(),
        }

        with open(self.catalog_registry_file, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)

    def _load_dataframe(self, file_path: Path):
        if not HAS_PANDAS:
            return None
        suffix = file_path.suffix.lower()
        if suffix == ".csv":
            return pd.read_csv(file_path)
        if suffix == ".json":
            try:
                return pd.read_json(file_path)
            except ValueError:
                return pd.read_json(file_path, lines=True)
        if suffix == ".parquet":
            return pd.read_parquet(file_path)
        return None

    async def fetch_catalog(self, limit: int = 50) -> list[dict[str, Any]]:
        """
        Scan datasets_dir for CSV, JSON, and Parquet files and import parsed records.
        """
        if not HAS_PANDAS:
            self.record_failure(
                "pandas not installed in lightweight API runtime; Kaggle batch imports execute in GitHub Actions."
            )
            return []
        imported_titles: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        try:
            candidate_files = sorted(
                [
                    p
                    for p in self.datasets_dir.iterdir()
                    if p.is_file()
                    and p.suffix.lower() in {".csv", ".json", ".parquet"}
                    and p.name != "dataset_manifest.json"
                ]
            )

            for file_path in candidate_files:
                if len(imported_titles) >= limit:
                    break
                df = self._load_dataframe(file_path)
                if df is None or df.empty:
                    continue

                for _, row in df.iterrows():
                    if len(imported_titles) >= limit:
                        break
                    canonical = _safe_str(
                        row.get("title") or row.get("name") or row.get("canonical_title")
                    )
                    if not canonical:
                        continue

                    raw_type = (_safe_str(row.get("type") or row.get("media_type")) or "movie").lower()
                    if raw_type in ("tv", "tv show", "tv_show", "series"):
                        norm_type = "tv_series"
                    elif raw_type in ("anime", "anime_series"):
                        norm_type = "anime_series"
                    elif raw_type in ("anime_film", "anime movie"):
                        norm_type = "anime_film"
                    else:
                        norm_type = raw_type if raw_type in {"movie", "tv_series", "anime_series", "anime_film", "ova", "ona", "special"} else "movie"

                    dedup_key = (canonical.lower(), norm_type)
                    if dedup_key in seen_keys:
                        continue

                    release_date_str = _safe_str(row.get("release_date"))
                    release_year = _safe_int(row.get("release_year") or row.get("year"))
                    if release_year is None and release_date_str:
                        try:
                            release_year = int(release_date_str.split("-")[0])
                        except (ValueError, IndexError):
                            release_year = None

                    if release_year is not None and release_year < settings.HISTORICAL_COVERAGE_START_YEAR:
                        continue

                    seen_keys.add(dedup_key)

                    raw_genres = _safe_str(row.get("genres"))
                    genres = [g.strip() for g in raw_genres.split(",") if g.strip()] if raw_genres else []

                    runtime_mins = _safe_int(row.get("runtime_minutes") or row.get("runtime"))

                    ratings: list[dict[str, Any]] = []
                    rating_val = _safe_float(
                        row.get("rating") or row.get("vote_average") or row.get("imdb_rating")
                    )
                    if rating_val is not None:
                        max_rating = _safe_float(row.get("max_rating")) or (100.0 if rating_val > 10.0 else 10.0)
                        norm_val = round((rating_val / max_rating) * 10.0, 2)
                        ratings.append(
                            {
                                "source_name": _safe_str(row.get("rating_source")) or f"Kaggle ({file_path.stem})",
                                "rating_value": rating_val,
                                "max_rating": max_rating,
                                "normalized_value": norm_val,
                                "vote_count": _safe_int(row.get("vote_count") or row.get("votes")),
                                "rating_type": "audience",
                                "source_url": _safe_str(row.get("source_url")),
                                "source_identifier": _safe_str(row.get("imdb_id") or row.get("id")),
                                "collected_at": datetime.utcnow(),
                            }
                        )

                    src_ids: dict[str, Any] = {"kaggle": file_path.name}
                    if _safe_str(row.get("imdb_id")):
                        src_ids["imdb"] = _safe_str(row.get("imdb_id"))
                    if _safe_str(row.get("tmdb_id")):
                        src_ids["tmdb"] = _safe_str(row.get("tmdb_id"))

                    imported_titles.append(
                        {
                            "canonical_title": canonical,
                            "original_title": _safe_str(row.get("original_title")) or canonical,
                            "alternative_titles": [],
                            "type": norm_type,
                            "original_language": _safe_str(row.get("original_language")) or "en",
                            "release_date": release_date_str,
                            "release_year": release_year,
                            "country": _safe_str(row.get("country")),
                            "genres": genres,
                            "synopsis": _safe_str(
                                row.get("synopsis") or row.get("description") or row.get("overview")
                            ),
                            "content_status": _safe_str(row.get("content_status")) or "released",
                            "franchise": None,
                            "poster_url": _safe_str(row.get("poster_url")),
                            "backdrop_url": None,
                            "official_website": None,
                            "source_identifiers": src_ids,
                            "metadata_completeness": 0.80,
                            "runtime_minutes": runtime_mins,
                            "runtime_source": f"Kaggle ({file_path.name})" if runtime_mins else None,
                            "runtime_verification_status": "verified" if runtime_mins else "unverified",
                            "announced_episodes": None,
                            "released_episodes": None,
                            "known_total_episodes": _safe_int(row.get("episodes")),
                            "estimated_total_episodes": None,
                            "unknown_total_episodes": False,
                            "ratings": ratings,
                        }
                    )

            self.record_success()
            return imported_titles
        except Exception as e:
            self.record_failure(f"Kaggle import error: {str(e)}")
            return []

    async def fetch_ratings(self, source_id: str) -> list[dict[str, Any]]:
        return []
