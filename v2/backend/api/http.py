"""Shared HTTP responses and cluster selection for dashboard routes."""
from fastapi.responses import JSONResponse


SECURITY_HEADERS = {
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'Content-Security-Policy': "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                               "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; connect-src 'self'",
}


def json_response(status, data):
    return JSONResponse(status_code=status, content=data)


def error_response(status, message):
    return JSONResponse(status_code=status, content={'error': message})


def cluster_view(state, cluster):
    """Resolve only public IDs registered for this installation."""
    return state.registry.resolve(cluster)
