"""Manage data sources and run PromQL range queries."""
import re

from fastapi import APIRouter
from pydantic import BaseModel, Field

from api.datasources import DataSourceError, EXPR_MAX, NAME_MAX, URL_MAX
from api.http import error_response, json_response
from api.state import State

DS_ID = re.compile(r'ds-[0-9a-f]{8}')


class DataSourceIn(BaseModel):
    name: str = Field(max_length=NAME_MAX * 4)  # the store checks the trimmed length
    url: str = Field(max_length=URL_MAX * 4)


class QueryIn(BaseModel):
    datasource: str = Field(max_length=32)
    expr: str = Field(max_length=EXPR_MAX * 4)
    minutes: int = 60
    step: int = 60


def datasources_router(state: State) -> APIRouter:
    router = APIRouter(prefix='/api')

    @router.get('/datasources')
    def list_datasources():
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
        if not state.datasources.remove(source_id):
            return error_response(404, 'Unknown data source.')
        return json_response(200, {'removed': source_id})

    @router.post('/query')
    def promql_query(body: QueryIn):
        try:
            return json_response(200, state.promql.query_range(body.datasource, body.expr, body.minutes, body.step))
        except DataSourceError as e:
            return error_response(400, str(e))
        except Exception:
            return error_response(502, 'Query failed. Check the data source and the expression.')

    return router
