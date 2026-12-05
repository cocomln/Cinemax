from datetime import datetime, timedelta
from typing import Any
import httpx
from app.ingestion.base import BaseProvider
from app.core.config import settings
from app.scoring.sentiment import analyzer


class RedditProvider(BaseProvider):
    """
    Reddit Discussions data adapter.
    Uses official OAuth endpoint when REDDIT_CLIENT_ID/SECRET are configured,
    otherwise queries public subreddit search endpoints with retries & etiquette headers.
    Gracefully degrades when rate-limited or blocked without fabricating metrics.
    """

    def __init__(self):
        super().__init__(name="Reddit Discussions", cost_status="Zero-Cost (Free Tier)")
        self._oauth_token: str | None = None
        self._token_expires_at: datetime | None = None

    def verify_credentials(self) -> tuple[bool, str]:
        if settings.REDDIT_CLIENT_ID and settings.REDDIT_CLIENT_SECRET:
            return True, "Reddit OAuth credentials configured"
        return True, "Operating in public feed search mode with standard User-Agent etiquette"

    async def _get_oauth_token(self, client: httpx.AsyncClient) -> str | None:
        if not (settings.REDDIT_CLIENT_ID and settings.REDDIT_CLIENT_SECRET):
            return None
        if (
            self._oauth_token
            and self._token_expires_at
            and datetime.utcnow() < self._token_expires_at
        ):
            return self._oauth_token

        try:
            resp = await self.request_with_retry(
                client,
                "POST",
                "https://www.reddit.com/api/v1/access_token",
                data={"grant_type": "client_credentials"},
                auth=(settings.REDDIT_CLIENT_ID, settings.REDDIT_CLIENT_SECRET),
                headers={"User-Agent": settings.REDDIT_USER_AGENT},
                max_retries=2,
            )
            if resp.status_code == 200:
                payload = resp.json()
                token = payload.get("access_token")
                expires_in = int(payload.get("expires_in", 3600))
                if token:
                    self._oauth_token = token
                    self._token_expires_at = datetime.utcnow() + timedelta(
                        seconds=max(60, expires_in - 60)
                    )
                    return token
        except Exception:
            pass
        return None

    async def fetch_discussions(
        self, title_query: str, subreddit: str = "movies", limit: int = 25
    ) -> dict[str, Any]:
        """
        Search relevant subreddit discussions for a specific title.
        """
        headers = {"User-Agent": settings.REDDIT_USER_AGENT}
        params = {
            "q": f'"{title_query}"',
            "restrict_sr": "1",
            "sort": "relevance",
            "t": "week",
            "limit": limit,
        }

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                token = await self._get_oauth_token(client)
                if token:
                    url = f"https://oauth.reddit.com/r/{subreddit}/search"
                    headers["Authorization"] = f"Bearer {token}"
                else:
                    url = f"https://www.reddit.com/r/{subreddit}/search.json"

                resp = await self.request_with_retry(
                    client, "GET", url, params=params, headers=headers, max_retries=2
                )
                if resp.status_code == 429:
                    self.record_failure(
                        "Reddit API rate limit (HTTP 429). Exponential backoff applied."
                    )
                    return {
                        "available": False,
                        "post_count": 0,
                        "comment_count": 0,
                        "unique_discussions": 0,
                        "engagement": 0,
                        "sentiment": {"positive": 0.0, "neutral": 1.0, "negative": 0.0},
                    }
                if resp.status_code != 200:
                    self.record_failure(f"Reddit HTTP {resp.status_code}")
                    return {
                        "available": False,
                        "post_count": 0,
                        "comment_count": 0,
                        "unique_discussions": 0,
                        "engagement": 0,
                        "sentiment": {"positive": 0.0, "neutral": 1.0, "negative": 0.0},
                    }

                children = resp.json().get("data", {}).get("children", [])
                post_count = len(children)
                total_comments = 0
                total_engagement = 0
                sentiments = []

                for child in children:
                    item = child.get("data", {})
                    score = max(0, int(item.get("score", 0)))
                    num_comments = max(0, int(item.get("num_comments", 0)))
                    total_comments += num_comments
                    total_engagement += score + num_comments

                    text_sample = f"{item.get('title', '')} {item.get('selftext', '')[:250]}".strip()
                    sentiments.append(analyzer.analyze_text(text_sample))

                if sentiments:
                    pos_avg = sum(s["positive"] for s in sentiments) / len(sentiments)
                    neg_avg = sum(s["negative"] for s in sentiments) / len(sentiments)
                    neu_avg = sum(s["neutral"] for s in sentiments) / len(sentiments)
                else:
                    pos_avg, neu_avg, neg_avg = 0.0, 1.0, 0.0

                self.record_success()
                return {
                    "available": True,
                    "post_count": post_count,
                    "comment_count": total_comments,
                    "unique_discussions": post_count,
                    "engagement": total_engagement,
                    "sentiment": {
                        "positive": round(pos_avg, 3),
                        "neutral": round(neu_avg, 3),
                        "negative": round(neg_avg, 3),
                    },
                }
        except Exception as e:
            self.record_failure(f"Reddit search error: {str(e)}")
            return {
                "available": False,
                "post_count": 0,
                "comment_count": 0,
                "unique_discussions": 0,
                "engagement": 0,
                "sentiment": {"positive": 0.0, "neutral": 1.0, "negative": 0.0},
            }

    async def fetch_catalog(self, limit: int = 50) -> list[dict[str, Any]]:
        return []

    async def fetch_ratings(self, source_id: str) -> list[dict[str, Any]]:
        return []
