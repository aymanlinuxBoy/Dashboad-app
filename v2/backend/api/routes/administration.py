"""Keycloak sign-in and administrator-only team management."""
from typing import Literal
from uuid import UUID

import jwt
from anyio import to_thread
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from api.auth import MIN_PASSWORD
from api.environments.access import AccessCatalog
from api.environments.configuration import Identifier
from api.http import error_response, json_response
from api.keycloak import DirectoryError, ORIGIN

FLOW_COOKIE = 'clusterpulse_login'


class NewUser(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$')
    password: SecretStr = Field(min_length=MIN_PASSWORD, max_length=256)
    role: Literal['read', 'write', 'admin']
    grants: dict[Identifier, Literal['read', 'write']] | None = None


class Access(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    enabled: bool


def administration_router(state):
    auth = state.auth
    directory = auth.keycloak
    origin = auth.public_origin or ORIGIN
    flow_cookie = '__Host-' + FLOW_COOKIE if auth.secure else FLOW_COOKIE
    flow_path = '/' if auth.secure else '/api/keycloak'

    directory.catalog = state.registrations.catalog if state.registrations else AccessCatalog.from_profile(state.profile)
    writable = sorted(state.rule_clusters)
    router = APIRouter()

    @router.get('/keycloak/login')
    async def start():
        try:
            url, browser = directory.begin()
        except DirectoryError as exc:
            return error_response(exc.status, exc.message)
        response = RedirectResponse(url, 303)
        response.set_cookie(flow_cookie, browser, path=flow_path, max_age=600, secure=auth.secure,
                            httponly=True, samesite='lax')
        return response

    @router.get('/keycloak/callback')
    async def callback(request: Request, state: str = '', code: str = ''):
        try:
            member = await to_thread.run_sync(directory.finish, state, request.cookies.get(flow_cookie), code)
            if member['username'].casefold() == auth.username.casefold():
                raise DirectoryError('Reserved administrator name.', 403)
        except (DirectoryError, jwt.PyJWTError, ValueError, KeyError, TypeError):
            response = RedirectResponse('/?signin=failed', 303)
        else:
            auth.logout(request.cookies.get(auth.cookie))
            token = auth.issue(member['username'], member['role'], member['id'], grants=member.get('grants'))
            response = RedirectResponse('/', 303)
            response.set_cookie(auth.cookie, token, secure=auth.secure, path='/', httponly=True, samesite='strict')
        response.delete_cookie(flow_cookie, path=flow_path, secure=auth.secure)
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    @router.get('/admin/users')
    def users(request: Request):
        try:
            members = directory.users()
        except DirectoryError as exc:
            return error_response(exc.status, exc.message)
        owner = dict(id=None, username=auth.username, role='admin', enabled=True)
        return json_response(200, {'users': [owner, *members], 'current': request.state.identity['subject'],
                                   'environments': directory.catalog.environments, 'writable': writable})

    @router.post('/admin/users')
    def create_user(request: Request, body: NewUser):
        if request.headers.get('origin', origin) != origin:
            return error_response(403, 'Unexpected origin.')
        username = body.username.lower()
        if username == auth.username.casefold() or username.startswith('service-account-'):
            return error_response(409, 'That username is reserved.')
        catalog = directory.catalog
        options = {}
        if catalog.environments and body.role != 'admin':
            if not body.grants or any(pair not in catalog.groups for pair in body.grants.items()):
                return error_response(400, 'Select one or more registered clusters.')
            if (body.role == 'write') != ('write' in body.grants.values()):
                return error_response(400, 'Choose permissions matching the account role.')
            if any(key not in writable and role == 'write' for key, role in body.grants.items()):
                return error_response(400, 'Rule changes are disabled for this cluster.')
            options['grants'] = body.grants
        elif body.grants is not None:
            return error_response(400, 'This account type does not support cluster assignments.')
        try:
            directory.create(username, body.role, body.password.get_secret_value(), **options)
        except DirectoryError as exc:
            return error_response(exc.status, exc.message)
        return json_response(201, {'username': username, 'role': body.role})

    @router.put('/admin/users/{subject}')
    async def access(request: Request, subject: UUID, body: Access):
        if request.headers.get('origin', origin) != origin:
            return error_response(403, 'Unexpected origin.')
        if str(subject) == request.state.identity['subject']:
            return error_response(403, 'You cannot change your own access.')
        try:
            await to_thread.run_sync(directory.set_enabled, str(subject), body.enabled)
        except DirectoryError as exc:
            return error_response(exc.status, exc.message)
        if not body.enabled:
            auth.revoke(str(subject))
        return json_response(200, {'enabled': body.enabled})

    return router
