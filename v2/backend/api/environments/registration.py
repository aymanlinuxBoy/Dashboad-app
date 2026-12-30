"""Append live connections to a v2 installation without rewriting its mounted profile."""
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import RLock
from typing import Literal

from pydantic import BaseModel, ConfigDict

from api.collector import build_jobs
from dashboard_core.kubernetes import Kube
from .access import AccessCatalog
from .configuration import Identifier, Text
from .probes import RegistrationError, check_kubernetes, exporter_summary


class Site(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    id: Identifier
    name: Text
    location: Text | None = None


class Registration(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    site: Site
    id: Identifier
    name: Text
    platform: Literal['Kubernetes', 'EKS', 'AKS', 'GKE', 'OpenShift', 'Slurm', 'Bare metal']
    target: Text

    @property
    def exporter(self):
        return self.platform in ('Slurm', 'Bare metal')


class Registrations:
    def __init__(self, state, datasource_path):
        self.state = state
        self.installation = state.profile.environment.id
        self.path = Path(datasource_path).with_name('environments.sqlite3') if datasource_path else None
        self.lock = RLock()
        self.items = {}
        self.features = {}
        self.catalog = AccessCatalog.from_profile(state.profile)
        if self.path and self.path.exists():
            with closing(sqlite3.connect(self.path)) as db:
                records = db.execute('SELECT config, features FROM registrations WHERE installation=? ORDER BY rowid',
                                     (self.installation,)).fetchall()
            for config, features in records:
                item = Registration.model_validate_json(config)
                self.validate(item, restoring=True)
                self.attach(item, features.split(','))

    def connections(self):
        return {c.context for c in self.state.profile.clusters} | {
            item.target for item in self.items.values() if not item.exporter}

    def uses_source(self, key):
        return any(item.exporter and item.target == key for item in self.items.values())

    def validate(self, item, *, restoring=False):
        if item.id in self.state.registry.labels:
            raise RegistrationError('This cluster ID is already registered.')
        site = item.site
        root = self.state.profile.environment
        if site.id == root.id and (site.name, site.location) != (root.name, root.location):
            raise RegistrationError('This environment ID belongs to the installation.')
        for existing in self.catalog.environments:
            if existing['id'] == site.id and (existing['name'], existing['location']) != (site.name, site.location):
                raise RegistrationError('Use the existing environment name and location for this ID.')
        taken = self.uses_source(item.target) if item.exporter else item.target in self.connections()
        if taken:
            raise RegistrationError('That connection is already registered.')
        if not restoring and item.exporter and not self.state.datasources.get(item.target):
            raise RegistrationError('Select a registered Prometheus data source dedicated to this target.')

    def probe(self, item):
        with self.lock:
            self.validate(item)
        return self.discover(item)

    def discover(self, item):
        if item.exporter:
            return exporter_summary(self.state, item, probe=True)['capabilities']
        return check_kubernetes(self.state, item.target)

    def register(self, item):
        features = self.probe(item)
        with self.lock:
            # Another administrator may have saved the same ID during the network check.
            self.validate(item)
            if not self.path:
                raise RegistrationError('No persistent data directory configured.')
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS registrations (installation TEXT, id TEXT, '
                           'config TEXT NOT NULL, features TEXT NOT NULL, PRIMARY KEY (installation, id))')
                db.execute('INSERT INTO registrations VALUES (?, ?, ?, ?)',
                           (self.installation, item.id, item.model_dump_json(), ','.join(features)))
            self.attach(item, features)
        return features

    def recheck(self, key):
        item = self.items.get(key)
        if not item:
            raise RegistrationError('Select a registration added through Settings.')
        features = self.discover(item)
        with self.lock:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('UPDATE registrations SET features=? WHERE installation=? AND id=?',
                           (','.join(features), self.installation, key))
            self.set_features(item, features)
        return features

    def set_features(self, item, features):
        if not item.exporter:
            gpu = self.state.gpu_clusters
            self.state.gpu_clusters = gpu | {item.id} if 'DCGM' in features else gpu - {item.id}
        self.features = {**self.features, item.id: features}

    def attach(self, item, features):
        state = self.state
        if not item.exporter:
            kube = Kube(state.kube.kubectl, item.target, state.profile.endpoints_for(None))
            state.kube_views[item.id] = kube
            state.promql.clusters['cluster-' + item.id] = kube
            if state.collector:
                # Preserve pending work and refresh times on the existing jobs.
                known = {job.name for job in state.collector.jobs}
                state.collector.jobs.extend(job for job in build_jobs(state) if job.name not in known)
        self.set_features(item, features)
        self.items = {**self.items, item.id: item}
        self.catalog = AccessCatalog.from_profile(state.profile, self.items.values())
        if state.auth.keycloak:
            state.auth.keycloak.catalog = self.catalog
        state.registry = replace(state.registry, labels={**state.registry.labels, item.id: item.name})

    def public_targets(self, grants):
        return {key: {'platform': item.platform, 'capabilities': self.features[key],
                      'environment': item.site.name}
                for key, item in self.items.items() if grants is None or key in grants}
