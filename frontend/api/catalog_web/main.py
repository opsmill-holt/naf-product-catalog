"""The catalog web service: read the catalog, and submit products, automation stacks and update suggestions
for review."""

import logging
import os
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from infrahub_sdk.exceptions import AuthenticationError
from infrahub_sdk.exceptions import Error as InfrahubError

from catalog_web import analysis
from catalog_web.catalog import CatalogCache
from catalog_web.infrahub import build_config, get_client, reset_client
from catalog_web.limits import SubmissionLimit
from catalog_web.stacks import Stack, submit_stack
from catalog_web.suggestions import Suggestion, submit_suggestion
from catalog_web.submissions import Submission, SubmissionError, submit

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Catalog web service", docs_url=None, redoc_url=None, openapi_url=None)
cache = CatalogCache()
limit = SubmissionLimit()
analyses = analysis.Analyses()

UNAVAILABLE = "The catalog is not available right now. Try again later."
TOO_MANY = "Too many submissions were sent in the last hour. Nothing was created. Please try again later."


def forget_client_when_refused(error: Exception) -> None:
    """Sign in again on the next request when Infrahub refused the credentials."""
    if isinstance(error, AuthenticationError):
        reset_client()


@app.get("/api/health")
async def health() -> dict[str, str]:
    try:
        build_config(os.environ)
    except RuntimeError as error:
        # An app without credentials must not look healthy: every request that needs Infrahub would fail.
        logger.error("%s", error)
        raise HTTPException(status_code=503, detail="The service has no credentials for Infrahub.")
    return {"status": "ok"}


@app.get("/api/catalog")
async def catalog() -> dict:
    try:
        return await cache.get(get_client())
    except (httpx.HTTPError, InfrahubError) as error:
        forget_client_when_refused(error)
        logger.exception("reading the catalog failed")
        raise HTTPException(status_code=503, detail=UNAVAILABLE)


@app.post("/api/submissions", status_code=201)
async def submissions(submission: Submission, request: Request) -> dict[str, str]:
    address = request.client.host if request.client else "unknown"
    if not limit.allow(address):
        logger.warning("submission refused: over the limit for %s or in total", address)
        return JSONResponse(status_code=429, content={"detail": TOO_MANY})
    try:
        reference = await submit(get_client(), submission)
    except SubmissionError as error:
        return JSONResponse(status_code=error.status_code, content={"detail": error.message})
    except (httpx.HTTPError, InfrahubError) as error:
        forget_client_when_refused(error)
        logger.exception("saving a submission failed")
        return JSONResponse(
            status_code=502,
            content={"detail": "Your submission was not saved. Nothing was created. Please try again."},
        )
    return {"reference": reference}


@app.post("/api/stacks", status_code=201)
async def stacks(stack: Stack, request: Request) -> dict[str, str]:
    address = request.client.host if request.client else "unknown"
    if not limit.allow(address):
        logger.warning("stack refused: over the limit for %s or in total", address)
        return JSONResponse(status_code=429, content={"detail": TOO_MANY})
    try:
        reference = await submit_stack(get_client(), stack)
    except SubmissionError as error:
        return JSONResponse(status_code=error.status_code, content={"detail": error.message})
    except (httpx.HTTPError, InfrahubError) as error:
        forget_client_when_refused(error)
        logger.exception("saving a stack failed")
        return JSONResponse(
            status_code=502,
            content={"detail": "Your stack was not saved. Nothing was created. Please try again."},
        )
    response = {"reference": reference}
    if analysis.enabled():
        # The stack is saved; a failure to start the review must not turn the submission into an error.
        try:
            catalog_data = await cache.get(get_client())
            facts = analysis.build_input(catalog_data, stack.products, stack.no_tool_blocks)
            response["analysis_id"] = analyses.start(get_client(), reference, facts)
        except Exception:
            logger.exception("could not start the stack review for %s", reference)
    return response


@app.get("/api/analyses/{analysis_id}")
async def stack_analysis(analysis_id: str) -> dict[str, str | None]:
    item = analyses.get(analysis_id)
    if item is None:
        raise HTTPException(status_code=404, detail="No review with this ID. Reviews are kept for an hour.")
    return {"status": item.status, "text": item.text}


@app.post("/api/suggestions", status_code=201)
async def suggestions(suggestion: Suggestion, request: Request) -> dict[str, str]:
    address = request.client.host if request.client else "unknown"
    if not limit.allow(address):
        logger.warning("suggestion refused: over the limit for %s or in total", address)
        return JSONResponse(status_code=429, content={"detail": TOO_MANY})
    try:
        reference = await submit_suggestion(get_client(), suggestion)
    except SubmissionError as error:
        return JSONResponse(status_code=error.status_code, content={"detail": error.message})
    except (httpx.HTTPError, InfrahubError) as error:
        forget_client_when_refused(error)
        logger.exception("saving a suggestion failed")
        return JSONResponse(
            status_code=502,
            content={"detail": "Your suggestion was not saved. Nothing was created. Please try again."},
        )
    return {"reference": reference}


def serve_web_app(application: FastAPI, directory: str | None) -> bool:
    """Serve the built web app from the service itself, so that one container answers for the page and for /api.

    Used by the image for the public sandbox, where an app has one address and one port. The beta deployment and the
    local setup keep serving the page apart (Caddy and Vite). Does nothing when the directory is not set or missing.
    Call it after the routes are declared: the mount at / answers every path that no route answers.
    """
    if not directory or not Path(directory).is_dir():
        return False

    # Caddy compresses the answers and adds these headers in the beta deployment. In the sandbox the service does.
    application.add_middleware(GZipMiddleware, minimum_size=500)

    @application.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    application.mount("/", StaticFiles(directory=directory, html=True), name="web")
    return True


serve_web_app(app, os.environ.get("WEB_DIST"))
