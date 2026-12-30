import tempfile
import unittest
from pathlib import Path

from api.alert_rules import RuleWriter
from api.environments.configuration import ConfigurationError, load_profile
from dashboard_core.kube_types import Endpoints, Service
from dashboard_core.kubernetes import Kube
from dashboard_core.loki import Loki, LOKI_SERVICE_PATH

EXAMPLES = Path(__file__).resolve().parent.parent / 'examples'
BASE = '''version: 2
environment: {id: e, name: E}
defaultCluster: a
clusters:
  - {id: a, context: ctx-a, lokiStream: a}
'''


def profile(extra):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / 'p.yaml'
        path.write_text(BASE + extra)
        return load_profile(path)


class ServiceProxy(unittest.TestCase):
    def test_http_and_https_paths(self):
        self.assertEqual(Service('ns', 'prom', 9090).proxy('/x'),
                         '/api/v1/namespaces/ns/services/prom:9090/proxy/x')
        self.assertEqual(Service('ns', 'prom', 443, 'https').proxy(),
                         '/api/v1/namespaces/ns/services/https:prom:443/proxy')

    def test_defaults_match_previous_hard_coded_values(self):
        e = Endpoints()
        self.assertEqual(e.prometheus.proxy(), '/api/v1/namespaces/monitoring/services/kube-prometheus-stack-prometheus:9090/proxy')
        self.assertEqual(e.alertmanager.proxy(), '/api/v1/namespaces/monitoring/services/kube-prometheus-stack-alertmanager:9093/proxy')
        self.assertEqual(e.loki.proxy(), LOKI_SERVICE_PATH)


class Configurable(unittest.TestCase):
    def test_kube_uses_configured_prometheus(self):
        paths = []
        kube = Kube('kubectl', 'c', Endpoints(prometheus=Service('obs', 'prom', 80)))
        kube._raw_text = lambda path: paths.append(path) or '{"status":"success","data":{"result":[]}}'
        kube._prom('up')
        self.assertTrue(paths[0].startswith('/api/v1/namespaces/obs/services/prom:80/proxy/api/v1/query?'))

    def test_loki_uses_configured_gateway(self):
        loki = Loki('kubectl', 'c', 'x', service=Service('obs', 'loki', 3100))
        self.assertEqual(loki.service_path, '/api/v1/namespaces/obs/services/loki:3100/proxy')

    def test_rule_writer_uses_namespace_and_release(self):
        e = Endpoints(rule_namespace='obs', rule_release='stack')
        writer = RuleWriter('kubectl', 'c', run=lambda *a, **k: None, endpoints=e)
        self.assertEqual(writer.endpoints.rule_namespace, 'obs')

    def test_profile_override_per_cluster(self):
        p = profile('''monitoring:
  prometheus: {namespace: obs, name: prom, port: 80}
''')
        self.assertEqual(p.endpoints_for(p.clusters[0]).prometheus.namespace, 'obs')
        self.assertEqual(p.endpoints_for(p.clusters[0]).alertmanager, Endpoints().alertmanager)
        q = profile('''monitoring:
  ruleRelease: base
''').clusters[0]
        self.assertIsNone(q.monitoring)

    def test_invalid_monitoring_is_rejected(self):
        with self.assertRaises(ConfigurationError):
            profile('monitoring:\n  prometheus: {namespace: "../x", name: p, port: 80}\n')
        with self.assertRaises(ConfigurationError):
            profile('monitoring:\n  dcgmPort: 0\n')
        with self.assertRaises(ConfigurationError):
            profile('monitoring:\n  unknown: 1\n')


class Examples(unittest.TestCase):
    def test_every_example_profile_validates(self):
        files = sorted(EXAMPLES.glob('*.yaml'))
        self.assertGreaterEqual(len(files), 4)
        for f in files:
            with self.subTest(f.name):
                load_profile(f)


if __name__ == '__main__':
    unittest.main()
