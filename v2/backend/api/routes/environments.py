"""Administrator onboarding and read-only platform telemetry."""
import sqlite3

import yaml
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, ValidationError

from api.environments.configuration import _Loader
from api.environments.probes import RegistrationError, contexts, exporter_summary
from api.environments.registration import Registration
from api.http import error_response, json_response


class ImportFile(BaseModel):
    yaml: str = Field(max_length=8192)


def environments_router(state):
    store = state.registrations
    router = APIRouter(prefix='/api')

    def same_origin(request):
        origin = request.headers.get('origin')
        return not origin or origin in {scheme + request.headers['host'] for scheme in ('http://', 'https://')}

    @router.get('/admin/environments')
    def inventory():
        warning = None
        try:
            available = contexts(state.kube.kubectl)
        except RegistrationError as exc:
            available, warning = [], str(exc)
        with store.lock:
            return {
                'environments': store.catalog.environments,
                'contexts': [key for key in available if key not in store.connections()],
                'sources': [{'id': s['id'], 'name': s['name']} for s in state.datasources.list()
                            if not store.uses_source(s['id'])],
                'targets': store.public_targets(None),
                'warning': warning,
            }

    @router.get('/admin/environments/{key}/export')
    def export_config(key: str):
        item = store.items.get(key)
        if not item:
            return error_response(404, 'Only UI registrations can be exported here.')
        return {'yaml': yaml.safe_dump(item.model_dump(), sort_keys=False, allow_unicode=True)}

    @router.post('/admin/environments/import')
    def parse_config(body: ImportFile):
        try:
            item = Registration.model_validate(yaml.load(body.yaml, Loader=_Loader))
            with store.lock:
                store.validate(item)
            return item
        except RegistrationError as exc:
            return error_response(400, str(exc))
        except (ValueError, yaml.YAMLError, RecursionError, OverflowError):
            return error_response(400, 'Invalid registration YAML. Use an exported registration as a template.')

    @router.post('/admin/environments/test')
    @router.post('/admin/environments')
    def connect(request: Request, body: dict):
        if not same_origin(request):
            return error_response(403, 'Unexpected origin.')
        try:
            item = Registration.model_validate(body)
            preview = request.url.path.rstrip('/').endswith('/test')
            features = store.probe(item) if preview else store.register(item)
            return json_response(200 if preview else 201, {'id': item.id, 'capabilities': features})
        except ValidationError:
            return error_response(400, 'Check the registration fields and IDs. Use lowercase letters, numbers, dashes or underscores.')
        except RegistrationError as exc:
            return error_response(400, str(exc))
        except (OSError, sqlite3.Error):
            return error_response(503, 'Cannot save the registration. Check the dashboard data volume.')

    @router.post('/admin/environments/{key}/recheck')
    def recheck(request: Request, key: str):
        if not same_origin(request):
            return error_response(403, 'Unexpected origin.')
        try:
            return {'capabilities': store.recheck(key)}
        except RegistrationError as exc:
            return error_response(400, str(exc))
        except sqlite3.Error:
            return error_response(503, 'Cannot update the registration. Check the dashboard data volume.')

    @router.get('/platform-metrics')
    def metrics(cluster: str):
        item = store.items.get(cluster)
        if not item or not item.exporter:
            return error_response(400, 'Select a Slurm or bare-metal target.')
        return exporter_summary(state, item)

    return router
