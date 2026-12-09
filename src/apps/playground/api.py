from fastapi import APIRouter

from .connections import ConnectionStore

router = APIRouter(tags=["playground"])
_connections = ConnectionStore()


@router.get("/connections")
def list_connections():
    return _connections.list()
