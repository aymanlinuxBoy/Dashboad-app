"""Dashboard sign-in, session metadata and sign-out."""
from anyio import CapacityLimiter, to_thread
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from api import auth as auth_module
from api.environments.access import restrict_flags
from api.http import SECURITY_HEADERS, error_response, json_response
from api.state import State

PUBLIC_API = {'/api/login', '/api/session', '/api/keycloak/login', '/api/keycloak/callback'}


class LoginIn(BaseModel):
    username: str = Field(default='', max_length=64)
    password: str = Field(default='', max_length=256)


def auth_router(state: State) -> APIRouter:
    router = APIRouter(prefix='/api')
    directory = state.auth and state.auth.keycloak
    if directory:
        from api.routes.administration import administration_router
        router.include_router(administration_router(state))

    def provider_flags(identity):
        provider_flags: dict[str, object] = {**state.providers.session_flags()}
        if state.profile:
            if state.dynamic:
                provider_flags.update(environment=state.registry.public_info(), gpuClusters=sorted(state.gpu_clusters),
                                      terminalEnabled=state.terminal_enabled, ruleClusters=sorted(state.rule_clusters),
                                      rulesEnabled=state.registry.default in state.rule_clusters)
            else:
                provider_flags['environment'] = state.profile.public_info()
            provider_flags['logsEnabled'] = bool(state.loki_cluster)
            provider_flags['alertmanagerEnabled'] = state.alertmanager_enabled
        if state.registrations and identity:
            provider_flags['registrationEnabled'] = identity['role'] == 'admin'
            provider_flags['targets'] = state.registrations.public_targets(identity['grants'])
        return provider_flags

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
        flags = {'keycloakEnabled': True, 'role': 'admin'} if directory else {}
        response = JSONResponse({'ok': True, 'user': state.auth.username, **flags, **provider_flags(state.auth.identity(token))}, headers=SECURITY_HEADERS)
        # HttpOnly keeps scripts from reading it; SameSite=Strict keeps other sites from sending it.
        response.set_cookie(state.auth.cookie, token, secure=state.auth.secure, httponly=True, samesite='strict', path='/')
        return response

    @router.get('/session')
    async def session(request: Request):
        enabled = state.auth is not None
        identity = state.auth.identity(request.cookies.get(state.auth.cookie)) if enabled else None
        payload = {'enabled': enabled, 'authenticated': bool(identity or not enabled),
                   'user': identity['user'] if identity else None}
        if directory:
            payload['keycloakEnabled'] = True
            if identity:
                payload['role'] = identity['role']
        if payload['authenticated']:
            payload.update(provider_flags(identity))
            if identity:
                restrict_flags(payload, state, identity['grants'])
        return json_response(200, payload)

    @router.post('/logout')
    async def logout(request: Request):
        if state.auth is not None:
            state.auth.logout(request.cookies.get(state.auth.cookie))
        response = JSONResponse({'ok': True}, headers=SECURITY_HEADERS)
        response.delete_cookie(state.auth.cookie if state.auth else auth_module.COOKIE, path='/',
                               secure=bool(state.auth and state.auth.secure))
        return response

    return router
