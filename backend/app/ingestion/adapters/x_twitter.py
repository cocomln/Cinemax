from typing import Any
from app.ingestion.base import BaseProvider
from app.core.config import settings


class XTwitterProvider(BaseProvider):
    """
    X (formerly Twitter) Data Provider Adapter.
    Adheres strictly to zero-cost principles: X API v2 Recent Search endpoints
    require a paid Basic tier subscription and are not permitted on the Free tier.
    Disabled safely so paid services are never silently invoked and metrics are never fabricated.
    """

    def __init__(self):
        super().__init__(
            name="X (formerly Twitter)",
            cost_status="Zero-Cost (Disabled: Search requires paid tier)",
        )
        # Keep disabled unless X offers permitted zero-cost search access
        self.is_enabled = False

    def verify_credentials(self) -> tuple[bool, str]:
        if not settings.X_BEARER_TOKEN:
            return (
                False,
                "X_BEARER_TOKEN not set; X v2 recent search requires a paid tier and is disabled under zero-cost rules.",
            )
        return (
            False,
            "X_BEARER_TOKEN detected, but X API v2 search endpoints are restricted on the Free tier without paid upgrade.",
        )

    async def fetch_catalog(self, limit: int = 50) -> list[dict[str, Any]]:
        return []

    async def fetch_ratings(self, source_id: str) -> list[dict[str, Any]]:
        return []

    async def fetch_mentions(self, title_query: str) -> dict[str, Any]:
        _, msg = self.verify_credentials()
        self.record_failure(msg)
        return {
            "post_count": 0,
            "engagement": 0,
            "available": False,
            "reason": msg,
        }
