"""Public cluster IDs for one installation. Access policies filter this set per session."""
from dataclasses import dataclass

from .configuration import Profile, RegistryProfile


@dataclass(frozen=True)
class ClusterRegistry:
    environment_id: str
    name: str
    default: str
    labels: dict[str, str]

    @classmethod
    def create(cls, profile: Profile | RegistryProfile | None, views):
        if profile is None:
            return cls('default', 'Kubernetes', 'downstream', {key: key for key in views})
        if isinstance(profile, RegistryProfile):
            labels = {c.id: c.name or c.id for c in profile.clusters}
            default = profile.defaultCluster
        else:
            labels = profile.public_info()['clusters']
            default = 'downstream'
        if labels.keys() != views.keys():
            raise ValueError('Cluster clients do not match the configured IDs.')
        return cls(profile.environment.id, profile.environment.name, default, labels)

    def resolve(self, requested):
        key = requested or self.default
        return key if key in self.labels else None

    def public_info(self):
        return {'id': self.environment_id, 'name': self.name, 'defaultCluster': self.default,
                'clusters': self.labels}
