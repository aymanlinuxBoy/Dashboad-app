"""Shared HTTP responses and cluster selection for dashboard routes."""
from fastapi.responses import JSONResponse


def json_response(status, data):
    return JSONResponse(status_code=status, content=data)


def error_response(status, message):
    return JSONResponse(status_code=status, content={'error': message})


def cluster_view(state, cluster):
    """Cluster view from ?cluster=, default downstream. None if unknown."""
    name = cluster or 'downstream'
    return name if name in state.kube_views else None
