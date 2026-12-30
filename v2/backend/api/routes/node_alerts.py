"""Translate node alert choices into a preview or a managed rule."""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from api.alert_rules import RuleError, writer_for
from api.http import cluster_view, error_response, json_response
from api.node_alerts import build as build_node_alert, node_instances, parse_phrase
from api.state import State


class NodeAlertIn(BaseModel):
    node: str = Field(max_length=80)
    metric: str = Field(max_length=10)
    operator: str = Field(default='>', max_length=1)
    threshold: int | None = None
    for_: str = Field(default='5m', alias='for', max_length=10)
    severity: str = Field(default='warning', max_length=10)
    preview: bool = False


class PhraseIn(BaseModel):
    text: str = Field(max_length=400)


def node_alerts_router(state: State) -> APIRouter:
    router = APIRouter(prefix='/api')

    @router.post('/node-alerts/parse')
    def parse_node_alert(body: PhraseIn):
        # Reads a plain sentence into the form's choices. Nothing is created here.
        try:
            return json_response(200, {'choices': parse_phrase(body.text)})
        except RuleError as e:
            return error_response(400, str(e))

    @router.post('/node-alerts')
    def node_alert(body: NodeAlertIn, cluster: str = ''):
        view = cluster_view(state, cluster)
        if view is None:
            return error_response(400, 'Unknown cluster.')
        # Plain choices (metric, operator, threshold) become a fixed rule scoped to one node.
        try:
            fields = build_node_alert(node_instances(state.kube_views[view]), body.node, body.metric, body.operator,
                                      body.threshold, body.for_, body.severity)
        except RuleError as e:
            return error_response(400, str(e))
        except Exception:
            return error_response(502, 'Node list unavailable. Check Prometheus access from the monitoring namespace.')
        if body.preview:
            return json_response(200, {'preview': fields})
        try:
            writer_for(state.kube_views[view]).create(fields['alert'], fields['expr'], fields['for'], fields['severity'], fields['summary'])
        except RuleError as e:
            return error_response(400, str(e))
        return json_response(201, {'created': fields['alert']})

    return router
