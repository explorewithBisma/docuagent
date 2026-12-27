"""DocuAgent API. Run with:  uvicorn backend.main:app --reload"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api import agent, auth, documents
from backend.config import Settings, get_settings
from backend.database import check_schema_current, engine
from backend.schemas import HealthResponse


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_schema_current(engine)    # refuses to start on an out-of-date database; it never changes it (the schema changes only with `alembic upgrade head`)
    yield


app = FastAPI(title="DocuAgent", version="0.1.0", description="Reads invoices and receipts, validates them, blocks duplicates, saves after you confirm.",
              lifespan=lifespan)
def add_cors(application: FastAPI, settings: Settings) -> None:
    """Lets the web pages named in CORS_ORIGINS call the API from a browser. Only those exact origins; no wildcard, no cookies."""
    application.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
                               allow_headers=["Content-Type"],
                               expose_headers=["Content-Disposition"])          # so the page can read the suggested file name of an export


add_cors(app, get_settings())
app.include_router(auth.router)
app.include_router(documents.router)
app.include_router(agent.router)


@app.get("/health", tags=["meta"], response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok")
