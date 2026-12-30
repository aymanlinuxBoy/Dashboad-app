"""Environment and cluster grants for the signed-in dashboard account."""
from dataclasses import dataclass

from .configuration import RegistryProfile

PREFIX = 'cp-access.'


@dataclass(frozen=True)
class AccessCatalog:
    environments: list
    groups: dict

    @classmethod
    def from_profile(cls, profile, additions=()):
        if not isinstance(profile, RegistryProfile):
            return cls([], {})
        environments = {}
        groups = {}
        targets = [(c.id, c.name or c.id, c.environment or profile.environment) for c in profile.clusters]
        targets.extend((item.id, item.name, item.site) for item in additions)
        for key, name, site in targets:
            entry = environments.setdefault(site.id, {
                'id': site.id, 'name': site.name, 'location': site.location, 'clusters': {},
            })
            entry['clusters'][key] = name
            # The profile, site and target IDs are validated and cannot contain dots.
            for role in ('read', 'write'):
                groups[(key, role)] = f'{PREFIX}{profile.environment.id}.{site.id}.{key}.{role}'
        return cls(list(environments.values()), groups)


def visible_registry(registry, grants):
    result = registry.public_info()
    if grants is not None:
        labels = {key: label for key, label in registry.labels.items() if key in grants}
        result['clusters'] = labels
        if registry.default not in labels:
            result['defaultCluster'] = next(iter(labels), None)
    return result


def restrict_flags(flags, state, grants):
    """Keep the installation default's integrations bound to that cluster."""
    if grants is None:
        return
    info = visible_registry(state.registry, grants)
    rules = sorted(key for key in state.rule_clusters if grants.get(key) == 'write')
    flags.update(environment=info, clusterRoles=grants, terminalEnabled=False,
                 gpuClusters=sorted(state.gpu_clusters.intersection(grants)),
                 ruleClusters=rules, rulesEnabled=info['defaultCluster'] in rules)
    if state.registry.default not in grants:
        flags.update(runaiEnabled=False, alertmanagerEnabled=False)
