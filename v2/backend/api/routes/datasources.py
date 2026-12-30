"""Manage data sources and run PromQL range queries."""
import re
from contextlib import nullcontext

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from api.datasources import DataSourceError, EXPR_MAX, NAME_MAX, URL_MAX
from api.http import error_response, json_response
from api.state import State

DS_ID = re.compile(r'ds-[0-9a-f]{8}')


class DataSourceIn(BaseModel):
    name: str = Field(max_length=NAME_MAX * 4)  # the store checks the trimmed length
    url: str = Field(max_length=URL_MAX * 4)


class QueryIn(BaseModel):
    datasource: str = Field(max_length=71)
    expr: str = Field(max_length=EXPR_MAX * 4)
    minutes: int = 60
    step: int = 60


def datasources_router(state: State) -> APIRouter:
    router = APIRouter(prefix='/api')

    @router.get('/datasources')
    def list_datasources(request: Request):
        if state.auth and request.state.identity['grants'] is not None:
            return json_response(200, {'sources': []})
        return json_response(200, {'sources': state.datasources.list()})

    @router.post('/datasources')
    def add_datasource(body: DataSourceIn):
        try:
            return json_response(201, state.datasources.add(body.name, body.url))
        except DataSourceError as e:
            return error_response(400, str(e))

    @router.delete('/datasources/{source_id}')
    def remove_datasource(source_id: str):
        if not DS_ID.fullmatch(source_id):
            return error_response(400, 'Unknown data source.')
        store = state.registrations
        with store.lock if store else nullcontext():
            if store and store.uses_source(source_id):
                return error_response(409, 'This source is in use by a registered environment.')
            if not state.datasources.remove(source_id):
                return error_response(404, 'Unknown data source.')
        return json_response(200, {'removed': source_id})

    @router.post('/query')
    def promql_query(request: Request, body: QueryIn):
        grants = request.state.identity['grants'] if state.auth else None
        if grants is not None and body.datasource not in {'cluster-' + key for key in grants}:
            return error_response(403, 'Data source outside your assigned clusters.')
        source = body.datasource
        if state.registrations and source.startswith('cluster-'):
            item = state.registrations.items.get(source.removeprefix('cluster-'))
            if item and item.exporter:
                source = item.target
        try:
            return json_response(200, state.promql.query_range(source, body.expr, body.minutes, body.step))
        except DataSourceError as e:
            return error_response(400, str(e))
        except Exception:
            return error_response(502, 'Query failed. Check the data source and the expression.')

    return router
