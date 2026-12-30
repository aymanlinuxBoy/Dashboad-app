"""Resolve the CLI and environment overrides before prompting for credentials."""
import os
from math import isfinite
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from dashboard_core.config import BASE, DASHBOARD_CONFIG_DEFAULT, DashboardConfig
from .workloads import RegistryWorkloads
from .configuration import ConfigurationError, RegistryProfile, Stream, Text, validate_runai_url

_CONTEXT = TypeAdapter(Text)
_STREAM = TypeAdapter(Stream)


def _override(value, default, validator, name):
    if value is None:
        return default
    try:
        return validator.validate_python(value.strip())
    except ValidationError:
        raise ConfigurationError(f'Invalid {name} override.') from None


def _selection(name, enabled, disabled, fallback):
    value = os.environ.get(name, fallback).strip().lower()
    if value not in (enabled, disabled):
        raise ConfigurationError(f'{name} must be {enabled} or {disabled}')
    return value == enabled


def resolve_settings(args, profile):
    """CLI and environment options take precedence over installation defaults."""
    if not 1 <= args.port <= 65535:
        raise ConfigurationError('PORT must be between 1 and 65535.')
    for name, value in [('LOG_CACHE_SECONDS', args.log_ttl), ('LOG_PREWARM_SECONDS', args.log_prewarm),
                        ('COLLECTOR_IDLE_SECONDS', args.collector_idle)]:
        if not isfinite(value) or value < 0:
            raise ConfigurationError(f'{name} must be a finite, nonnegative number.')
    integrations = profile.integrations if profile else None
    mode = 'runai' if not integrations or integrations.runai.enabled else 'kubernetes'
    args.runai_enabled = _selection('DASHBOARD_MODE', 'runai', 'kubernetes', mode) and not args.no_runai
    args.gpu_enabled = _selection('GPU_PROVIDER', 'dcgm', 'disabled', integrations.gpu if integrations else 'dcgm')
    args.availability_enabled = _selection('AVAILABILITY_PROVIDER', 'prometheus', 'disabled',
                                           integrations.availability if integrations else 'prometheus')
    if profile:
        args.projects = args.projects or integrations.runai.projects
        args.runai_base_url = args.runai_base_url or integrations.runai.baseUrl
        if args.runai_enabled:
            if not args.runai_base_url:
                raise ConfigurationError('Set integrations.runai.baseUrl or RUNAI_BASE_URL to enable Run:ai.')
            validate_runai_url(args.runai_base_url)
            args.runai_base_url = args.runai_base_url.rstrip('/')
        args.loki_context = _override(args.loki_context, integrations.lokiContext, _CONTEXT, 'Loki context')
        if isinstance(profile, RegistryProfile):
            if any((args.kube_context, args.control_context, args.loki_cluster, args.control_loki_cluster)):
                raise ConfigurationError('Version 2 uses cluster contexts and stream labels from YAML. '
                                         'Remove legacy context and stream overrides.')
            if 'GPU_PROVIDER' in os.environ:
                for cluster in profile.clusters:
                    cluster.gpu = 'dcgm' if args.gpu_enabled else 'disabled'
            streams = [c.lokiStream for c in profile.clusters]
            if args.loki_context:
                if not all(streams) or len(set(streams)) != len(streams):
                    raise ConfigurationError('Loki requires a distinct lokiStream per registered cluster.')
            elif any(streams) or args.log_prewarm:
                raise ConfigurationError('Loki streams and prewarming require a gateway context.')
        else:
            compute, management = profile.compute, profile.management
            args.kube_context = _override(args.kube_context, compute.context, _CONTEXT, 'compute context')
            if not management and (args.control_context or args.control_loki_cluster):
                raise ConfigurationError('Control settings require a management cluster in the profile.')
            args.control_context = _override(args.control_context, management.context if management else None,
                                             _CONTEXT, 'management context')
            args.loki_cluster = _override(args.loki_cluster, compute.lokiStream, _STREAM, 'compute Loki stream')
            args.control_loki_cluster = _override(args.control_loki_cluster, management.lokiStream if management else None,
                                                  _STREAM, 'management Loki stream')
            if args.loki_context and (not args.loki_cluster or (management and not args.control_loki_cluster)):
                raise ConfigurationError('Loki requires a lokiStream for each configured cluster.')
            if not args.loki_context and (args.loki_cluster or args.control_loki_cluster or args.log_prewarm):
                raise ConfigurationError('Loki streams and prewarming require a gateway context.')
        if not args.workload_config and profile.workloadConfig:
            args.workload_config = str(Path(args.environment_config).parent / profile.workloadConfig)
    else:
        args.kube_context = args.kube_context or 'downstream'
        args.control_context = args.control_context or 'upstream'
        args.runai_base_url = args.runai_base_url or BASE
        args.loki_context = args.loki_context or 'upstream'
        args.loki_cluster = args.loki_cluster or 'downstream'
        args.control_loki_cluster = args.control_loki_cluster or 'local'
    if isinstance(profile, RegistryProfile):
        args.workload_config = RegistryWorkloads(profile, args.workload_config)
    else:
        args.workload_config = args.workload_config or DASHBOARD_CONFIG_DEFAULT
        if profile or args.check_config:
            config = DashboardConfig(args.workload_config)
            config.get()
            if config.error:
                raise ConfigurationError('Cannot load workload configuration. Check its path and JSON schema.')
    if not args.no_collector and args.log_prewarm and args.log_prewarm > args.log_ttl:
        raise ConfigurationError('LOG_PREWARM_SECONDS must not exceed LOG_CACHE_SECONDS.')
