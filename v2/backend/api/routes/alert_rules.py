"""List and manage the dashboard's Prometheus rules."""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from api.alert_rules import RuleError, list_with_health, writer_for
from api.http import cluster_view, error_response, json_response
from api.state import State


class AlertRuleIn(BaseModel):
    alert: str = Field(max_length=80)
    expr: str = Field(max_length=600)
    for_: str = Field(alias='for', max_length=10)
    severity: str = Field(max_length=10)
    summary: str = Field(default='', max_length=300)


def alert_rules_router(state: State) -> APIRouter:
    router = APIRouter(prefix='/api')

    @router.get('/alert-rules')
    def list_alert_rules(cluster: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            return json_response(200, list_with_health(state.kube_views[view]))
        except RuleError as e:
            return error_response(502, str(e))

    @router.post('/alert-rules')
    def create_alert_rule(body: AlertRuleIn, cluster: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            fields = writer_for(state.kube_views[view]).create(body.alert, body.expr, body.for_, body.severity, body.summary)
        except RuleError as e:
            return error_response(400, str(e))
        return json_response(201, {'created': fields['alert']})

    @router.delete('/alert-rules/{alert}')
    def delete_alert_rule(alert: str, cluster: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        try:
            writer_for(state.kube_views[view]).delete(alert)
        except RuleError as e:
            return error_response(400, str(e))
        return json_response(200, {'deleted': alert})

    return router
