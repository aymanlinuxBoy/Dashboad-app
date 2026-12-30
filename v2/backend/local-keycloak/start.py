"""Start the isolated local identity provider. Keep its database across restarts."""
import os
from pathlib import Path
import secrets
import subprocess

folder = Path(__file__).resolve().parent
secret = folder.parent / 'data' / 'keycloak-client'
directory = secret.with_name('keycloak-directory')
name = 'clusterpulse-local-keycloak'
image = 'quay.io/keycloak/keycloak:26.8.4'
secret.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
for path in (secret, directory):
    if not path.exists():
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as f:
            f.write(secrets.token_urlsafe(48))
existing = subprocess.check_output(['docker', 'ps', '-a', '--format', '{{.Names}}'], text=True).splitlines()
if name in existing:
    subprocess.run(['docker', 'start', name], check=True)
else:
    subprocess.run([
        'docker', 'run', '-d', '--name', name, '-p', '127.0.0.1:8096:8080',
        '-v', 'clusterpulse-keycloak-data:/opt/keycloak/data',
        '-v', f'{folder}/clusterpulse-realm.json:/opt/keycloak/data/import/clusterpulse-realm.json:ro',
        '-e', 'CLUSTERPULSE_CLIENT_SECRET', '-e', 'CLUSTERPULSE_DIRECTORY_SECRET',
        image, 'start-dev', '--import-realm',
        '--hostname=http://127.0.0.1:8096',
    ], env={**os.environ, 'CLUSTERPULSE_CLIENT_SECRET': secret.read_text().strip(),
            'CLUSTERPULSE_DIRECTORY_SECRET': directory.read_text().strip()}, check=True)
print('Local Keycloak starts on http://127.0.0.1:8096. Run the dashboard with KEYCLOAK_SECRET_FILE=' + str(secret))
