from datetime import datetime, timedelta


FEATURE_NAMES = [
    "current_score",
    "velocity",
    "coverage",
    "days_to_release",
    "is_upcoming",
    "is_ongoing",
    "is_movie",
    "is_anime",
    "post_count",
    "engagement_rate",
    "pos_sentiment",
    "hist_change_7d",
]


def extract_features_at_timestamp(
    title,
    historical_observations=None,
    social_metrics=None,
    as_of_dt: datetime | None = None,
    override_current_score: float | None = None,
) -> dict[str, float]:
    """
    Extract time-consistent features for ML prediction strictly using information
    available at or before `as_of_dt` to prevent data leakage.
    """
    now = as_of_dt or datetime.utcnow()

    # Days since or until release relative to `now`
    days_to_release = 0.0
    if title.release_date:
        try:
            parts = [int(p) for p in str(title.release_date).split("-")]
            if len(parts) == 3:
                rel_dt = datetime(parts[0], parts[1], parts[2])
                days_to_release = (rel_dt - now).total_seconds() / 86400.0
            elif len(parts) == 1:
                rel_dt = datetime(parts[0], 1, 1)
                days_to_release = (rel_dt - now).total_seconds() / 86400.0
        except Exception:
            days_to_release = 0.0

    is_upcoming = 1.0 if (title.content_status == "upcoming" or days_to_release > 0) else 0.0
    is_ongoing = 1.0 if title.content_status == "ongoing" else 0.0
    is_movie = 1.0 if title.type in ["movie", "anime_film"] else 0.0
    is_anime = 1.0 if ("anime" in title.type or title.type in ["ova", "ona"]) else 0.0

    # Strictly filter observations <= now
    valid_obs = []
    if historical_observations:
        valid_obs = sorted(
            [
                o
                for o in historical_observations
                if o.metric_name == "popularity_score" and o.timestamp <= now
            ],
            key=lambda x: x.timestamp,
        )

    if override_current_score is not None:
        current_score = float(override_current_score)
    elif valid_obs:
        current_score = float(valid_obs[-1].metric_value)
    else:
        current_score = float(title.current_popularity_score or 0.0)

    # Historical 7d change computed strictly from observations <= now
    hist_change_7d = 0.0
    if len(valid_obs) >= 2:
        cutoff = now - timedelta(days=7)
        older = [o for o in valid_obs if o.timestamp <= cutoff]
        anchor = older[-1] if older else valid_obs[0]
        hist_change_7d = float(valid_obs[-1].metric_value - anchor.metric_value)

    velocity = (
        hist_change_7d
        if as_of_dt is not None
        else float(title.popularity_growth_velocity or 0.0)
    )
    coverage = float(title.popularity_source_coverage or 0.0)

    # Strictly filter social metrics <= now
    post_count = 0.0
    engagement_rate = 0.0
    pos_sentiment = 0.0
    if social_metrics:
        recent_social = [
            m
            for m in social_metrics
            if m.collected_at <= now and m.collected_at >= now - timedelta(days=7)
        ]
        if recent_social:
            total_posts = sum(m.post_count + m.comment_count for m in recent_social)
            total_eng = sum(m.engagement_count for m in recent_social)
            post_count = float(total_posts)
            engagement_rate = float(total_eng) / max(1.0, post_count)
            pos_sentiment = float(
                sum(m.positive_sentiment for m in recent_social) / len(recent_social)
            )

    return {
        "current_score": current_score,
        "velocity": velocity,
        "coverage": coverage,
        "days_to_release": days_to_release,
        "is_upcoming": is_upcoming,
        "is_ongoing": is_ongoing,
        "is_movie": is_movie,
        "is_anime": is_anime,
        "post_count": post_count,
        "engagement_rate": engagement_rate,
        "pos_sentiment": pos_sentiment,
        "hist_change_7d": hist_change_7d,
    }


def extract_title_features(
    title, historical_observations=None, social_metrics=None
) -> dict[str, float]:
    """Convenience wrapper for live inference at current UTC timestamp."""
    return extract_features_at_timestamp(
        title=title,
        historical_observations=historical_observations,
        social_metrics=social_metrics,
        as_of_dt=None,
    )
