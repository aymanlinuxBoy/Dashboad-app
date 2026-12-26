"""Dashboard sign-in, session metadata and sign-out."""
from anyio import CapacityLimiter, to_thread
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from api import auth as auth_module
from api.http import SECURITY_HEADERS, error_response, json_response
from api.state import State

PUBLIC_API = {'/api/login', '/api/session'}


class LoginIn(BaseModel):
    username: str = Field(default='', max_length=64)
    password: str = Field(default='', max_length=256)


def auth_router(state: State) -> APIRouter:
    router = APIRouter(prefix='/api')

    provider_flags = state.providers.session_flags()
    # Give password verification its own worker slot even when monitoring reads occupy
    # the default pool. Serialize attempts so concurrent failures share the lockout.
    login_slot = CapacityLimiter(1)

    @router.post('/login')
    async def login(body: LoginIn):
        if state.auth is None:
            return error_response(400, 'Sign-in is not enabled.')
        try:
            token = await to_thread.run_sync(state.auth.login, body.username, body.password, limiter=login_slot)
        except auth_module.Locked:
            return error_response(429, 'Too many failed sign-in attempts. Wait a minute and try again.')
        if token is None:
            return error_response(401, 'Wrong user name or password.')
        response = JSONResponse({'ok': True, 'user': state.auth.username, **provider_flags}, headers=SECURITY_HEADERS)
        # HttpOnly keeps scripts from reading it; SameSite=Strict keeps other sites from sending it.
        response.set_cookie(auth_module.COOKIE, token, httponly=True, samesite='strict', path='/')
        return response

    @router.get('/session')
    async def session(request: Request):
        enabled = state.auth is not None
        signed_in = enabled and state.auth.valid(request.cookies.get(auth_module.COOKIE))
        payload = {'enabled': enabled, 'authenticated': bool(signed_in or not enabled),
                   'user': state.auth.username if signed_in else None}
        if payload['authenticated']:
            payload.update(provider_flags)
        return json_response(200, payload)

    @router.post('/logout')
    async def logout(request: Request):
        if state.auth is not None:
            state.auth.logout(request.cookies.get(auth_module.COOKIE))
        response = JSONResponse({'ok': True}, headers=SECURITY_HEADERS)
        response.delete_cookie(auth_module.COOKIE, path='/')
        return response

    return router
