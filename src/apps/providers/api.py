from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from ... import network_policy

from ..playground.connections import ConnectionConflict
from .service import ProviderForm, ProviderService


def _redact_validation_errors(errors):
    """Keep validation details without returning submitted values."""
    return [
        {"loc": list(error["loc"]), "msg": error["msg"], "type": error["type"]}
        for error in errors
    ]


class _SafeProviderRoute(APIRoute):
    def get_route_handler(self):
        original_route_handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await original_route_handler(request)
            except RequestValidationError as exc:
                return JSONResponse(
                    status_code=422,
                    content={"detail": _redact_validation_errors(exc.errors())},
                )

        return handle


router = APIRouter(tags=["providers"], route_class=_SafeProviderRoute)
service = ProviderService()


def call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ConnectionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("")
def providers():
    return service.connections.list()


@router.get("/options")
def options():
    return service.options()


class NetworkSettingsInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    direct: StrictBool
    revision: str = Field(min_length=1, max_length=40)


@router.get('/network')
def network_settings(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return call(network_policy.settings)


@router.put('/network')
def save_network_settings(form: NetworkSettingsInput):
    try:
        return network_policy.save_settings(form.direct, form.revision)
    except network_policy.NetworkConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("")
def save(form: ProviderForm):
    return call(service.save, form)


@router.post("/models")
def models(form: ProviderForm):
    return call(service.models, form)


@router.post("/presets/{preset_id}/open")
def open_preset(preset_id: str):
    return call(service.open_preset, preset_id)


@router.post("/test")
def test(form: ProviderForm):
    return call(service.test, form)


@router.post("/{ident}/secret")
def reveal(ident: str, response: Response, expected_revision: str | None = None):
    response.headers["Cache-Control"] = "no-store"
    row = call(service.connections.get, ident, secret=True)
    call(service.connections.check_revision, row, expected_revision, required=True)
    return {"api_key": row["api_key"]}


@router.delete("/{ident}")
def delete(ident: str, expected_revision: str | None = None):
    call(service.connections.delete, ident, expected_revision, require_revision=True)
    return {"ok": True}
