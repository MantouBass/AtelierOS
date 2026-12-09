"""FastAPI host for AtelierOS and its active routers."""

import hashlib
import json
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ...local_http_security import install_local_http_security
from ...network_policy import install_network_policy
from ...runtime import APP_ID, APP_NAME, APP_VERSION, PROJECT_ROOT, get_data_dir, prepare_runtime
from ...utils import setup_logging
from ...utils.ffmpeg_tools import install_routes as install_ffmpeg_routes
from ...utils.system_check import run_system_checks

# Configure the local runtime before router modules construct their services.
prepare_runtime()
install_network_policy()
setup_logging()

from ..playground.api import router as playground_router
from ..providers.api import router as providers_router
from ..studio_plugins.api import router as studio_plugins_router

@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield


app = FastAPI(title=f"{APP_NAME} API", version=APP_VERSION, lifespan=lifespan)
app.include_router(playground_router, prefix="/playground")
app.include_router(studio_plugins_router, prefix="/studio-plugins")
app.include_router(providers_router, prefix="/providers")


@app.exception_handler(RequestValidationError)
async def safe_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    # Validation errors can echo the entire submitted form, including a new key.
    detail = [
        {"loc": list(error["loc"]), "msg": error["msg"], "type": error["type"]}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": detail})


def _data_reset_epoch() -> str | None:
    try:
        value = json.loads((get_data_dir() / "data-reset.json").read_text(encoding="utf-8")).get("epoch")
        return value if isinstance(value, str) and len(value) <= 128 else None
    except (OSError, ValueError, AttributeError):
        return None


@app.get("/health")
def health_check():
    """Report backend liveness and compatibility for the UI and uptime checks."""
    project_root = os.path.normpath(str(PROJECT_ROOT))
    root_hash = hashlib.sha256(project_root.lower().encode("utf-8")).hexdigest()
    return {
        "ok": True,
        "application": APP_ID,
        "project_root_hash": root_hash,
        "production_media_policy": 2,
        "data_reset_epoch": _data_reset_epoch(),
        "workflow_library_version": 1,
        "project_text_tools_version": 1,
        "version": APP_VERSION,
        "time": time.time(),
    }


@app.get("/system/check")
def check_system():
    """Check system dependencies (ffmpeg, etc.) and configuration."""
    return run_system_checks()


install_ffmpeg_routes(app)
install_local_http_security(app)
