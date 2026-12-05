from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any
import asyncio
import httpx


class BaseProvider(ABC):
    """
    Abstract base adapter for all Cinemax data ingestion providers.
    Ensures modularity, rate-limit awareness, retries/timeouts, error isolation,
    and strict provenance tracking.
    """

    def __init__(self, name: str, cost_status: str = "Zero-Cost (Free)"):
        self.name = name
        self.cost_status = cost_status
        self.last_sync: datetime | None = None
        self.last_error: str | None = None
        self.is_enabled: bool = True

    @abstractmethod
    async def fetch_catalog(self, limit: int = 50) -> list[dict[str, Any]]:
        """Fetch title metadata records from the provider."""
        pass

    @abstractmethod
    async def fetch_ratings(self, source_id: str) -> list[dict[str, Any]]:
        """Fetch rating data with explicit provenance."""
        pass

    @abstractmethod
    def verify_credentials(self) -> tuple[bool, str]:
        """Verify whether required zero-cost credentials are present and valid."""
        pass

    def record_success(self) -> None:
        self.last_sync = datetime.utcnow()
        self.last_error = None

    def record_failure(self, error_msg: str) -> None:
        self.last_error = error_msg

    async def request_with_retry(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        auth: tuple[str, str] | None = None,
        headers: dict[str, str] | None = None,
        max_retries: int = 3,
        backoff_base: float = 1.0,
    ) -> httpx.Response:
        """
        Execute an HTTP request with exponential backoff and rate-limit (429) handling.
        """
        last_exc: Exception | None = None
        for attempt in range(max_retries):
            try:
                response = await client.request(
                    method=method,
                    url=url,
                    params=params,
                    json=json_body,
                    data=data,
                    auth=auth,
                    headers=headers,
                )
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After")
                    try:
                        wait_s = min(10.0, float(retry_after)) if retry_after else backoff_base * (2**attempt)
                    except ValueError:
                        wait_s = backoff_base * (2**attempt)
                    if attempt < max_retries - 1:
                        await asyncio.sleep(wait_s)
                        continue
                    return response

                if 500 <= response.status_code < 600 and attempt < max_retries - 1:
                    await asyncio.sleep(backoff_base * (2**attempt))
                    continue

                return response
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                last_exc = exc
                if attempt < max_retries - 1:
                    await asyncio.sleep(backoff_base * (2**attempt))
                else:
                    raise

        assert last_exc is not None
        raise last_exc
