import asyncio
import sys
from app.db.init_db import init_db
from app.db.session import MASKED_DATABASE_URL
from app.ingestion.pipeline import pipeline


async def main() -> int:
    print(f"Initializing database ({MASKED_DATABASE_URL})...")
    init_db()
    print("Running Cinemax ingestion, popularity scoring, ML forecasting, and arena resolution...")
    result = await pipeline.run_pipeline()
    print("Pipeline run summary:")
    print(result)

    if result.get("status") == "failed":
        print("ERROR: Pipeline failed critically.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
