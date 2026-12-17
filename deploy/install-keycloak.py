from pathlib import Path
import os,secrets,shutil,subprocess
root=Path(__file__).resolve().parents[1]
keys=Path('/var/www/keys/.env')
config={}
for line in keys.read_text().splitlines():
 k,sep,v=line.partition('=')
 if sep:config[k]=v.strip().strip('\"\'')
if 'KC_DB_PASSWORD' not in config:
 exists=subprocess.check_output(['runuser','-u','postgres','--','psql','-tAc',"SELECT 1 FROM pg_database WHERE datname='keycloak'"]).strip()
 if exists:raise RuntimeError('Existing keycloak database requires inspection; left intact.')
 password=secrets.token_hex(32)
 sql=f"CREATE USER keycloak WITH PASSWORD '{password}';\nCREATE DATABASE keycloak OWNER keycloak;\n"
 subprocess.run(['runuser','-u','postgres','--','psql','-v','ON_ERROR_STOP=1'],input=sql.encode(),stdout=subprocess.DEVNULL,check=True)
 backup=keys.with_name('.env.before-keycloak-'+secrets.token_hex(4));shutil.copy2(keys,backup);backup.chmod(0o600)
 with keys.open('a') as f:
  f.write('\nKC_DB_PASSWORD='+password+'\nKC_BOOTSTRAP_ADMIN_PASSWORD='+secrets.token_urlsafe(40)+'\n')
 keys.chmod(0o600)
Path('/opt/keycloak-container').mkdir(exist_ok=True)
shutil.copy2(root/'.container-tools/nerdctl','/opt/keycloak-container/nerdctl')
unit='''[Unit]
Description=Keycloak container
After=containerd.service postgresql.service network-online.target
Requires=containerd.service
[Service]
EnvironmentFile=/var/www/keys/.env
Environment=KC_DB=postgres
Environment=KC_DB_URL=jdbc:postgresql://127.0.0.1:5432/keycloak
Environment=KC_DB_USERNAME=keycloak
Environment=KC_BOOTSTRAP_ADMIN_USERNAME=admin
Environment="JAVA_OPTS_KC_HEAP=-Xms128m -Xmx640m"
ExecStart=/opt/keycloak-container/nerdctl run --rm --name keycloak-auth --net host --memory 1280m --env KC_DB --env KC_DB_URL --env KC_DB_USERNAME --env KC_DB_PASSWORD --env KC_BOOTSTRAP_ADMIN_USERNAME --env KC_BOOTSTRAP_ADMIN_PASSWORD --env JAVA_OPTS_KC_HEAP quay.io/keycloak/keycloak:26.8.2 start --http-enabled=true --http-host=127.0.0.1 --http-port=5520 --hostname=https://auth.ai.msheriff.com --proxy-headers=xforwarded
ExecStop=/opt/keycloak-container/nerdctl stop -t 20 keycloak-auth
Restart=on-failure
RestartSec=10
TimeoutStartSec=180
TimeoutStopSec=40
[Install]
WantedBy=multi-user.target
'''
(root/'deploy/keycloak.service').write_text(unit)
shutil.copy2(root/'deploy/keycloak.service','/etc/systemd/system/keycloak.service')
subprocess.run(['systemctl','daemon-reload'],check=True)
subprocess.run(['systemctl','enable','--now','keycloak.service'],check=True)
