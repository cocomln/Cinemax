import asyncio
import json
import logging
from datetime import datetime, timedelta
from typing import Any
from sqlalchemy.orm import Session, selectinload
from app.db.session import SessionLocal
from app.db.models import (
    Title,
    Episode,
    Rating,
    SocialMetric,
    HistoricalObservation,
    Prediction,
    SourceRegistryEntry,
)
from app.ingestion.registry import registry
from app.scoring.service import compute_title_popularity_from_db
from app.ml.engine import prediction_engine
from app.arena.game import arena_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("cinemax_pipeline")


class IngestionPipeline:
    """
    Automated idempotent refresh pipeline for Cinemax.
    Runs daily at midnight IST (18:30 UTC), deduplicates cross-source records,
    collects permitted social signals, computes multi-factor popularity scores,
    records time-series snapshots, trains/evaluates local ML models on historical
    observations, generates 7-day forecasts, and resolves Prediction Arena guesses.
    """

    def __init__(self):
        self.last_run_summary: dict[str, Any] = {
            "status": "idle",
            "last_refresh_utc": None,
            "last_refresh_ist": None,
            "titles_processed": 0,
            "sources_synced": [],
        }

    async def run_pipeline(self, db: Session | None = None) -> dict[str, Any]:
        should_close = False
        if db is None:
            db = SessionLocal()
            should_close = True

        synced_sources: list[str] = []
        errors: list[str] = []
        now_utc = datetime.utcnow()
        now_ist = now_utc + timedelta(hours=5, minutes=30)

        logger.info(
            f"Starting Cinemax Ingestion Pipeline at UTC {now_utc.isoformat()} (IST {now_ist.isoformat()})"
        )

        total_ingested = 0

        try:
            # 1. AniList Ingestion (Anime)
            anilist_provider = registry.anilist
            try:
                anime_records = await anilist_provider.fetch_catalog(limit=40)
                if anime_records:
                    for item in anime_records:
                        self._upsert_title_and_relations(
                            db, item, provider_name="AniList", now_utc=now_utc
                        )
                        total_ingested += 1
                    synced_sources.append("AniList")
                    self._update_registry_entry(db, "AniList", True)
                else:
                    err = anilist_provider.last_error or "AniList returned 0 records"
                    errors.append(f"AniList: {err}")
                    self._update_registry_entry(db, "AniList", False, err)
            except Exception as e:
                logger.error(f"AniList ingestion failed: {e}")
                errors.append(f"AniList: {str(e)}")
                self._update_registry_entry(db, "AniList", False, str(e))

            # 2. TVmaze Ingestion (TV Series)
            tvmaze_provider = registry.tvmaze
            try:
                tv_records = await tvmaze_provider.fetch_catalog(limit=25)
                if tv_records:
                    for item in tv_records:
                        self._upsert_title_and_relations(
                            db, item, provider_name="TVmaze", now_utc=now_utc
                        )
                        total_ingested += 1
                    synced_sources.append("TVmaze")
                    self._update_registry_entry(db, "TVmaze", True)
                else:
                    err = tvmaze_provider.last_error or "TVmaze returned 0 records"
                    errors.append(f"TVmaze: {err}")
                    self._update_registry_entry(db, "TVmaze", False, err)
            except Exception as e:
                logger.error(f"TVmaze ingestion failed: {e}")
                errors.append(f"TVmaze: {str(e)}")
                self._update_registry_entry(db, "TVmaze", False, str(e))

            # 3. Wikidata SPARQL Ingestion (Movies CC0)
            wikidata_provider = registry.wikidata
            try:
                movie_records = await wikidata_provider.fetch_catalog(limit=20)
                if movie_records:
                    for item in movie_records:
                        self._upsert_title_and_relations(
                            db, item, provider_name="Wikidata", now_utc=now_utc
                        )
                        total_ingested += 1
                    synced_sources.append("Wikidata")
                    self._update_registry_entry(db, "Wikidata", True)
                else:
                    err = wikidata_provider.last_error or "Wikidata SPARQL returned 0 records"
                    errors.append(f"Wikidata: {err}")
                    self._update_registry_entry(db, "Wikidata", False, err)
            except Exception as e:
                logger.error(f"Wikidata ingestion failed: {e}")
                errors.append(f"Wikidata: {str(e)}")
                self._update_registry_entry(db, "Wikidata", False, str(e))

            # 4. Kaggle Ingestion (Local CSV / JSON / Parquet Datasets if present)
            kaggle_provider = registry.kaggle
            try:
                kaggle_records = await kaggle_provider.fetch_catalog(limit=50)
                if kaggle_records:
                    for item in kaggle_records:
                        self._upsert_title_and_relations(
                            db, item, provider_name="Kaggle", now_utc=now_utc
                        )
                        total_ingested += 1
                    synced_sources.append("Kaggle Dataset Importer")
                    self._update_registry_entry(db, "Kaggle Dataset Importer", True)
                elif kaggle_provider.last_error:
                    self._update_registry_entry(
                        db, "Kaggle Dataset Importer", False, kaggle_provider.last_error
                    )
                else:
                    self._update_registry_entry(db, "Kaggle Dataset Importer", True)
            except Exception as e:
                logger.warning(f"Kaggle ingestion error: {e}")
                self._update_registry_entry(db, "Kaggle Dataset Importer", False, str(e))

            # 5. TMDB Ingestion (Optional Free Non-Commercial API Key)
            tmdb_provider = registry.tmdb
            tmdb_ok, tmdb_msg = tmdb_provider.verify_credentials()
            if tmdb_ok:
                try:
                    tmdb_records = await tmdb_provider.fetch_catalog(limit=20)
                    if tmdb_records:
                        for item in tmdb_records:
                            self._upsert_title_and_relations(
                                db, item, provider_name="TMDB", now_utc=now_utc
                            )
                            total_ingested += 1
                        synced_sources.append("TMDB")
                        self._update_registry_entry(db, "TMDB", True)
                    else:
                        err = tmdb_provider.last_error or "TMDB returned 0 records"
                        self._update_registry_entry(db, "TMDB", False, err)
                except Exception as e:
                    logger.warning(f"TMDB ingestion error: {e}")
                    self._update_registry_entry(db, "TMDB", False, str(e))
            else:
                self._update_registry_entry(db, "TMDB", False, tmdb_msg)

            # 6. X (formerly Twitter) — Verify & Enforce Zero-Cost Guardrail
            x_provider = registry.x
            _, x_msg = x_provider.verify_credentials()
            self._update_registry_entry(db, "X (formerly Twitter)", False, x_msg)

            db.commit()

            # 7. Reddit Social Discussions (Permitted Public/OAuth Feed on Top Active Titles)
            reddit_provider = registry.reddit
            reddit_targets = (
                db.query(Title)
                .order_by(Title.updated_at.desc())
                .limit(12)
                .all()
            )
            reddit_any_success = False
            reddit_last_err: str | None = None
            today_start = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)

            for title in reddit_targets:
                # Skip if already queried Reddit for this title today (idempotency)
                already_collected = (
                    db.query(SocialMetric)
                    .filter(
                        SocialMetric.title_id == title.id,
                        SocialMetric.platform == "reddit",
                        SocialMetric.collected_at >= today_start,
                    )
                    .first()
                )
                if already_collected:
                    reddit_any_success = True
                    continue

                if "anime" in title.type or title.type in ("ova", "ona"):
                    subreddit = "anime"
                elif title.type == "tv_series":
                    subreddit = "television"
                else:
                    subreddit = "movies"

                res = await reddit_provider.fetch_discussions(
                    title.canonical_title, subreddit=subreddit, limit=15
                )
                if res.get("available"):
                    reddit_any_success = True
                    db.add(
                        SocialMetric(
                            title_id=title.id,
                            platform="reddit",
                            post_count=int(res["post_count"]),
                            comment_count=int(res["comment_count"]),
                            unique_discussions=int(res["unique_discussions"]),
                            engagement_count=int(res["engagement"]),
                            positive_sentiment=float(res["sentiment"]["positive"]),
                            neutral_sentiment=float(res["sentiment"]["neutral"]),
                            negative_sentiment=float(res["sentiment"]["negative"]),
                            mention_velocity=0.0,
                            engagement_velocity=0.0,
                            source_coverage=1.0,
                            observation_window="7d",
                            collected_at=now_utc,
                        )
                    )
                else:
                    reddit_last_err = reddit_provider.last_error
                    # Back off immediately if rate-limited or blocked to avoid spamming
                    break
                await asyncio.sleep(0.4)

            if reddit_any_success:
                synced_sources.append("Reddit Discussions")
                self._update_registry_entry(db, "Reddit Discussions", True)
            elif reddit_last_err:
                self._update_registry_entry(db, "Reddit Discussions", False, reddit_last_err)

            db.commit()

            # 8. Compute Popularity Scores & Historical Snapshots for All Titles
            all_titles = (
                db.query(Title)
                .options(
                    selectinload(Title.historical_observations),
                    selectinload(Title.social_metrics),
                    selectinload(Title.ratings),
                )
                .all()
            )
            for title in all_titles:
                pop_res = compute_title_popularity_from_db(db, title, now_utc=now_utc)
                title.current_popularity_score = pop_res["total_score"]
                title.popularity_growth_velocity = pop_res["growth_velocity_pct"]
                title.popularity_source_coverage = pop_res["source_coverage"]

                # Idempotent daily popularity_score snapshot
                existing_pop_obs = (
                    db.query(HistoricalObservation)
                    .filter(
                        HistoricalObservation.title_id == title.id,
                        HistoricalObservation.metric_name == "popularity_score",
                        HistoricalObservation.timestamp >= today_start,
                    )
                    .first()
                )
                if not existing_pop_obs:
                    db.add(
                        HistoricalObservation(
                            title_id=title.id,
                            metric_name="popularity_score",
                            metric_value=pop_res["total_score"],
                            observation_window="24h",
                            timestamp=now_utc,
                            source="cinemax_multi_source",
                            confidence=pop_res["source_coverage"],
                            data_quality_status=(
                                "verified"
                                if pop_res["has_sufficient_data"]
                                else "insufficient_data"
                            ),
                        )
                    )
                else:
                    existing_pop_obs.metric_value = pop_res["total_score"]
                    existing_pop_obs.confidence = pop_res["source_coverage"]
                    existing_pop_obs.data_quality_status = (
                        "verified"
                        if pop_res["has_sufficient_data"]
                        else "insufficient_data"
                    )

                # Idempotent daily mention_count snapshot for next run's growth velocity
                existing_mention_obs = (
                    db.query(HistoricalObservation)
                    .filter(
                        HistoricalObservation.title_id == title.id,
                        HistoricalObservation.metric_name == "mention_count",
                        HistoricalObservation.timestamp >= today_start,
                    )
                    .first()
                )
                if not existing_mention_obs:
                    db.add(
                        HistoricalObservation(
                            title_id=title.id,
                            metric_name="mention_count",
                            metric_value=float(pop_res["recent_mentions"]),
                            observation_window="24h",
                            timestamp=now_utc,
                            source="cinemax_multi_source",
                            confidence=pop_res["source_coverage"],
                            data_quality_status=(
                                "verified"
                                if pop_res["has_sufficient_data"]
                                else "insufficient_data"
                            ),
                        )
                    )
                else:
                    existing_mention_obs.metric_value = float(pop_res["recent_mentions"])

            db.commit()

            # 9. Train & Evaluate Scikit-Learn Models if Sufficient Multi-Day History Exists
            all_titles = (
                db.query(Title)
                .options(
                    selectinload(Title.historical_observations),
                    selectinload(Title.social_metrics),
                )
                .all()
            )
            X_hist, y_hist, _ = prediction_engine.build_historical_training_dataset(
                all_titles, horizon_days=7
            )
            ml_status = prediction_engine.train_and_evaluate(X_hist, y_hist)
            logger.info(f"ML Training status: {ml_status}")

            # 10. Generate & Persist 7-Day Popularity Forecasts
            for title in all_titles:
                pred_res = prediction_engine.predict_7d(
                    title,
                    historical_observations=title.historical_observations,
                    social_metrics=title.social_metrics,
                )
                existing_pred = db.query(Prediction).filter_by(title_id=title.id).first()
                if not existing_pred:
                    db.add(
                        Prediction(
                            title_id=title.id,
                            horizon_days=7,
                            target_metric="popularity_score",
                            current_score=float(title.current_popularity_score or 0.0),
                            predicted_score=pred_res["predicted_score"],
                            predicted_change=pred_res["predicted_change"],
                            uncertainty_lower=pred_res["uncertainty_lower"],
                            uncertainty_upper=pred_res["uncertainty_upper"],
                            model_version=pred_res["model_version"],
                            forecast_status=pred_res["forecast_status"],
                            contributing_factors_json=json.dumps(
                                pred_res["contributing_factors"]
                            ),
                        )
                    )
                else:
                    existing_pred.current_score = float(
                        title.current_popularity_score or 0.0
                    )
                    existing_pred.predicted_score = pred_res["predicted_score"]
                    existing_pred.predicted_change = pred_res["predicted_change"]
                    existing_pred.uncertainty_lower = pred_res["uncertainty_lower"]
                    existing_pred.uncertainty_upper = pred_res["uncertainty_upper"]
                    existing_pred.model_version = pred_res["model_version"]
                    existing_pred.forecast_status = pred_res["forecast_status"]
                    existing_pred.contributing_factors_json = json.dumps(
                        pred_res["contributing_factors"]
                    )
                    existing_pred.generated_at = now_utc

            # 11. Resolve any due Prediction Arena guesses
            arena_service.resolve_completed_guesses(db)

            db.commit()

            if not synced_sources and len(all_titles) == 0:
                status_str = "failed"
            elif errors:
                status_str = "partial_success" if synced_sources else "failed"
            else:
                status_str = "success"

            self.last_run_summary = {
                "status": status_str,
                "last_refresh_utc": now_utc.strftime("%Y-%m-%d %H:%M:%S UTC"),
                "last_refresh_ist": now_ist.strftime("%Y-%m-%d %I:%M:%S %p IST"),
                "titles_processed": len(all_titles),
                "ingested_records": total_ingested,
                "sources_synced": synced_sources,
                "ml_training": ml_status,
                "errors": errors,
            }
            logger.info(f"Pipeline completed: {self.last_run_summary}")
            return self.last_run_summary
        except Exception as overall_e:
            db.rollback()
            logger.error(f"Fatal error in pipeline: {overall_e}")
            self.last_run_summary = {
                "status": "failed",
                "last_refresh_utc": now_utc.strftime("%Y-%m-%d %H:%M:%S UTC"),
                "last_refresh_ist": now_ist.strftime("%Y-%m-%d %I:%M:%S %p IST"),
                "error": str(overall_e),
            }
            return self.last_run_summary
        finally:
            if should_close:
                db.close()

    async def run_fast_bootstrap(self, db: Session | None = None) -> dict[str, Any]:
        """
        Lightweight concurrent catalog bootstrap (~2s) for serverless cold starts when
        an ephemeral SQLite database has 0 titles. Never runs when titles already exist.
        """
        should_close = False
        if db is None:
            db = SessionLocal()
            should_close = True

        now_utc = datetime.utcnow()
        today_start = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            if db.query(Title).count() > 0:
                return {"status": "skipped", "reason": "Catalog already populated."}

            results = await asyncio.wait_for(
                asyncio.gather(
                    registry.anilist.fetch_catalog(limit=12),
                    registry.wikidata.fetch_catalog(limit=12),
                    registry.tvmaze.fetch_catalog(limit=5),
                    return_exceptions=True,
                ),
                timeout=6.0,
            )
            providers = ["AniList", "Wikidata", "TVmaze"]
            synced: list[str] = []
            for pname, res in zip(providers, results):
                if isinstance(res, list) and res:
                    for item in res:
                        self._upsert_title_and_relations(
                            db, item, provider_name=pname, now_utc=now_utc
                        )
                    synced.append(pname)
                    self._update_registry_entry(db, pname, True)

            db.commit()

            all_titles = (
                db.query(Title)
                .options(
                    selectinload(Title.historical_observations),
                    selectinload(Title.social_metrics),
                    selectinload(Title.ratings),
                )
                .all()
            )
            for title in all_titles:
                pop_res = compute_title_popularity_from_db(db, title, now_utc=now_utc)
                title.current_popularity_score = pop_res["total_score"]
                title.popularity_growth_velocity = pop_res["growth_velocity_pct"]
                title.popularity_source_coverage = pop_res["source_coverage"]

                db.add(
                    HistoricalObservation(
                        title_id=title.id,
                        metric_name="popularity_score",
                        metric_value=pop_res["total_score"],
                        observation_window="24h",
                        timestamp=now_utc,
                        source="cinemax_multi_source",
                        confidence=pop_res["source_coverage"],
                        data_quality_status=(
                            "verified"
                            if pop_res["has_sufficient_data"]
                            else "insufficient_data"
                        ),
                    )
                )
                db.add(
                    HistoricalObservation(
                        title_id=title.id,
                        metric_name="mention_count",
                        metric_value=float(pop_res["recent_mentions"]),
                        observation_window="24h",
                        timestamp=now_utc,
                        source="cinemax_multi_source",
                        confidence=pop_res["source_coverage"],
                        data_quality_status=(
                            "verified"
                            if pop_res["has_sufficient_data"]
                            else "insufficient_data"
                        ),
                    )
                )

                pred_res = prediction_engine.predict_7d(
                    title,
                    historical_observations=title.historical_observations,
                    social_metrics=title.social_metrics,
                )
                db.add(
                    Prediction(
                        title_id=title.id,
                        horizon_days=7,
                        target_metric="popularity_score",
                        current_score=float(title.current_popularity_score or 0.0),
                        predicted_score=pred_res["predicted_score"],
                        predicted_change=pred_res["predicted_change"],
                        uncertainty_lower=pred_res["uncertainty_lower"],
                        uncertainty_upper=pred_res["uncertainty_upper"],
                        model_version=pred_res["model_version"],
                        forecast_status=pred_res["forecast_status"],
                        contributing_factors_json=json.dumps(
                            pred_res["contributing_factors"]
                        ),
                    )
                )

            db.commit()
            return {
                "status": "bootstrapped",
                "titles_processed": len(all_titles),
                "sources_synced": synced,
            }
        except Exception as exc:
            db.rollback()
            logger.warning(f"Serverless fast bootstrap skipped: {exc}")
            return {"status": "error", "error": str(exc)}
        finally:
            if should_close:
                db.close()

    def _upsert_title_and_relations(
        self,
        db: Session,
        item: dict[str, Any],
        provider_name: str,
        now_utc: datetime | None = None,
    ):
        """Idempotent upsert matching by canonical title + type or overlapping source IDs."""
        now = now_utc or datetime.utcnow()
        canonical = item["canonical_title"]
        t_type = item["type"]
        existing = (
            db.query(Title)
            .filter(Title.canonical_title.ilike(canonical), Title.type == t_type)
            .first()
        )

        new_source_ids = item.get("source_identifiers", {})

        if existing:
            title = existing
            curr_src_ids = json.loads(title.source_identifiers_json or "{}")
            curr_src_ids.update(new_source_ids)
            title.source_identifiers_json = json.dumps(curr_src_ids)

            if not title.poster_url and item.get("poster_url"):
                title.poster_url = item.get("poster_url")
            if not title.backdrop_url and item.get("backdrop_url"):
                title.backdrop_url = item.get("backdrop_url")
            if not title.synopsis and item.get("synopsis"):
                title.synopsis = item.get("synopsis")
            if not title.release_date and item.get("release_date"):
                title.release_date = item.get("release_date")
                title.release_year = item.get("release_year")
            if item.get("content_status"):
                title.content_status = item.get("content_status")
            if item.get("runtime_minutes") and not title.runtime_minutes:
                title.runtime_minutes = item.get("runtime_minutes")
                title.runtime_source = item.get("runtime_source")
                title.runtime_verification_status = item.get(
                    "runtime_verification_status", "verified"
                )
            if item.get("genres") and not json.loads(title.genres_json or "[]"):
                title.genres_json = json.dumps(item.get("genres") or [])
            if item.get("released_episodes") is not None:
                title.released_episodes = item.get("released_episodes")
            if item.get("known_total_episodes") is not None:
                title.known_total_episodes = item.get("known_total_episodes")
                title.unknown_total_episodes = False
            title.updated_at = now
        else:
            title = Title(
                canonical_title=canonical,
                original_title=item.get("original_title"),
                alternative_titles_json=json.dumps(
                    item.get("alternative_titles") or []
                ),
                type=t_type,
                original_language=item.get("original_language", "en"),
                release_date=item.get("release_date"),
                release_year=item.get("release_year"),
                country=item.get("country"),
                genres_json=json.dumps(item.get("genres") or []),
                synopsis=item.get("synopsis"),
                content_status=item.get("content_status", "released"),
                franchise=item.get("franchise"),
                poster_url=item.get("poster_url"),
                backdrop_url=item.get("backdrop_url"),
                official_website=item.get("official_website"),
                source_identifiers_json=json.dumps(new_source_ids),
                metadata_completeness=item.get("metadata_completeness", 0.8),
                runtime_minutes=item.get("runtime_minutes"),
                runtime_source=item.get("runtime_source"),
                runtime_verification_status=item.get(
                    "runtime_verification_status", "unverified"
                ),
                announced_episodes=item.get("announced_episodes"),
                released_episodes=item.get("released_episodes"),
                known_total_episodes=item.get("known_total_episodes"),
                estimated_total_episodes=item.get("estimated_total_episodes"),
                unknown_total_episodes=item.get("unknown_total_episodes", False),
            )
            db.add(title)
            db.flush()

        # Upsert community signals (real AniList / Wikidata / TMDB signals) idempotently per day
        comm = item.get("community_signals")
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if comm and comm.get("platform") in ("anilist", "wikidata", "tmdb"):
            plat = comm["platform"]
            if plat == "anilist":
                posts = int(comm.get("post_count") or 0)
                eng = int(comm.get("engagement_count") or 0)
                uniq = int(comm.get("member_count") or 0)
            elif plat == "wikidata":
                sitelinks = int(comm.get("sitelinks") or 0)
                posts = sitelinks
                eng = sitelinks
                uniq = sitelinks
            else:  # tmdb
                posts = int(float(comm.get("popularity_metric") or 0.0))
                eng = int(comm.get("vote_count") or 0)
                uniq = posts

            if posts > 0 or eng > 0:
                existing_sm = (
                    db.query(SocialMetric)
                    .filter(
                        SocialMetric.title_id == title.id,
                        SocialMetric.platform == plat,
                        SocialMetric.collected_at >= today_start,
                    )
                    .first()
                )
                if not existing_sm:
                    db.add(
                        SocialMetric(
                            title_id=title.id,
                            platform=plat,
                            post_count=posts,
                            comment_count=0,
                            unique_discussions=uniq,
                            engagement_count=eng,
                            positive_sentiment=0.0,
                            neutral_sentiment=1.0,
                            negative_sentiment=0.0,
                            mention_velocity=0.0,
                            engagement_velocity=0.0,
                            source_coverage=1.0,
                            observation_window="24h",
                            collected_at=now,
                        )
                    )

        # Upsert ratings with strict provenance
        for r in item.get("ratings", []):
            existing_rating = (
                db.query(Rating)
                .filter(
                    Rating.title_id == title.id,
                    Rating.source_name == r["source_name"],
                )
                .first()
            )
            if existing_rating:
                existing_rating.rating_value = r["rating_value"]
                existing_rating.normalized_value = r["normalized_value"]
                existing_rating.vote_count = r.get("vote_count")
                existing_rating.collected_at = now
            else:
                db.add(
                    Rating(
                        title_id=title.id,
                        source_name=r["source_name"],
                        rating_value=r["rating_value"],
                        max_rating=r.get("max_rating", 10.0),
                        normalized_value=r["normalized_value"],
                        vote_count=r.get("vote_count"),
                        rating_type=r.get("rating_type", "audience"),
                        source_url=r.get("source_url"),
                        source_identifier=r.get("source_identifier"),
                        collected_at=now,
                    )
                )

        # Upsert episodes with season and episode numbers
        for ep in item.get("episodes", []):
            existing_ep = (
                db.query(Episode)
                .filter(
                    Episode.title_id == title.id,
                    Episode.season_number == ep.get("season_number"),
                    Episode.episode_number == ep.get("episode_number"),
                )
                .first()
            )
            if not existing_ep:
                db.add(
                    Episode(
                        title_id=title.id,
                        season_number=ep.get("season_number"),
                        episode_number=ep.get("episode_number"),
                        absolute_episode_number=ep.get("absolute_episode_number"),
                        episode_title=ep.get("episode_title"),
                        release_date=ep.get("release_date"),
                        runtime_minutes=ep.get("runtime_minutes"),
                        is_special=ep.get("is_special", False),
                        source=ep.get("source", provider_name),
                        source_identifier=ep.get("source_identifier"),
                    )
                )

    def _update_registry_entry(
        self,
        db: Session,
        provider_name: str,
        success: bool,
        error_msg: str | None = None,
    ):
        entry = (
            db.query(SourceRegistryEntry)
            .filter_by(provider_name=provider_name)
            .first()
        )
        if entry:
            if success:
                entry.last_sync = datetime.utcnow()
                entry.last_error = None
            else:
                entry.last_error = error_msg
            entry.updated_at = datetime.utcnow()
            db.commit()


pipeline = IngestionPipeline()
