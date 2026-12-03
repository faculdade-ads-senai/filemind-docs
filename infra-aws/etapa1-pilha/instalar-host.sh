#!/usr/bin/env bash
set -euo pipefail

artefatos="s3://$1"
bucket_documentos="$2"
banco_host="$3"
banco_segredo="$4"
lambda_perguntar="$5"
regiao="$6"

trabalho="$(mktemp -d)"
trap 'rm -rf -- "$trabalho"' EXIT

export AWS_DEFAULT_REGION="$regiao"
export AWS_PAGER=""
dnf install -y java-21-amazon-corretto-devel nginx python3.12 python3.12-pip unzip docker
install -d -m 0755 /opt/filemind /opt/filemind/web
install -d -m 0700 /etc/filemind

aws s3 cp "$artefatos/fontes.zip" "$trabalho/fontes.zip" --only-show-errors
aws s3 cp "$artefatos/frontend.zip" "$trabalho/frontend.zip" --only-show-errors
aws s3 cp "$artefatos/ponte-lambda.py" /opt/filemind/ponte-lambda.py --only-show-errors
unzip -q "$trabalho/fontes.zip" -d "$trabalho/fontes"
unzip -oq "$trabalho/frontend.zip" -d /opt/filemind/web

cd "$trabalho/fontes/filemind-backend"
MAVEN_USER_HOME=/var/cache/filemind-maven bash mvnw -B -Dmaven.test.skip=true package
install -m 0644 target/filemind-0.0.1-SNAPSHOT.jar /opt/filemind/backend.jar
python3.12 -m venv /opt/filemind/venv
/opt/filemind/venv/bin/pip --disable-pip-version-check install 'boto3>=1.42,<2'

(
    umask 077
    aws secretsmanager get-secret-value --secret-id "$banco_segredo" \
        --query SecretString --output text > "$trabalho/banco.json"
    python3 - "$trabalho/banco.json" "$banco_host" "$bucket_documentos" "$regiao" > /etc/filemind/aplicacao.env <<'PY'
import json
import sys

arquivo, host, bucket, regiao = sys.argv[1:]
with open(arquivo, encoding="utf-8") as entrada:
    segredo = json.load(entrada)

valores = {
    "DB_URL": f"jdbc:postgresql://{host}:5432/filemind?sslmode=require",
    "DB_USER": segredo["username"],
    "DB_PASSWORD": segredo["password"],
    "AWS_REGION": regiao,
    "AWS_S3_BUCKET": bucket,
    "FILEMIND_ARMAZENAMENTO": "s3",
    "SERVER_ADDRESS": "127.0.0.1",
}
for chave, valor in valores.items():
    print(f"{chave}={valor}")
PY
)
chmod 600 /etc/filemind/aplicacao.env
printf 'AWS_DEFAULT_REGION=%s\nFILEMIND_LAMBDA_PERGUNTAR=%s\n' "$regiao" "$lambda_perguntar" \
    > /etc/filemind/ponte.env
rm -f -- "$trabalho/banco.json"

cat > /etc/systemd/system/filemind-backend.service <<'UNIT'
[Unit]
Description=FileMind backend
Wants=network-online.target
After=network-online.target

[Service]
DynamicUser=yes
EnvironmentFile=/etc/filemind/aplicacao.env
ExecStart=/usr/bin/java -Xmx768m -jar /opt/filemind/backend.jar
Restart=on-failure

[Install]
WantedBy=multi-user.target
UNIT

cat > /etc/systemd/system/filemind-rag.service <<'UNIT'
[Unit]
Description=FileMind Lambda HTTP bridge
Wants=network-online.target
After=network-online.target

[Service]
DynamicUser=yes
EnvironmentFile=/etc/filemind/ponte.env
ExecStart=/opt/filemind/venv/bin/python /opt/filemind/ponte-lambda.py
Restart=on-failure

[Install]
WantedBy=multi-user.target
UNIT

cat > /etc/nginx/nginx.conf <<'NGINX'
user nginx;
events {}
http {
    include /etc/nginx/mime.types;
    default_type application/octet-stream;

    server {
        listen 127.0.0.1:8081;
        root /opt/filemind/web;

        location /api/ {
            proxy_pass http://127.0.0.1:8080/;
        }

        location = /rag/perguntar {
            proxy_read_timeout 135s;
            proxy_pass http://127.0.0.1:8001/perguntar;
        }

        location / {
            try_files $uri $uri/ /index.html;
        }
    }
}
NGINX

systemctl daemon-reload
systemctl enable filemind-backend filemind-rag nginx docker
systemctl restart filemind-backend filemind-rag nginx docker

monitoramento=/opt/filemind/monitoramento
install -d -m 0755 "$monitoramento/datasources" "$monitoramento/dashboards"

cat > "$monitoramento/prometheus.yml" <<'YAML'
global:
  scrape_interval: 15s
scrape_configs:
  - job_name: filemind-ec2
    static_configs:
      - targets: ['127.0.0.1:9100']
YAML

cat > "$monitoramento/datasources/prometheus.yml" <<'YAML'
apiVersion: 1
datasources:
  - name: Prometheus
    uid: filemind-prometheus
    type: prometheus
    access: proxy
    url: http://127.0.0.1:9090
    isDefault: true
    editable: false
YAML

cat > "$monitoramento/dashboards/provider.yml" <<'YAML'
apiVersion: 1
providers:
  - name: FileMind
    folder: FileMind
    type: file
    options:
      path: /var/lib/grafana/painel-filemind
YAML

cat > "$monitoramento/filemind.json" <<'JSON'
{
  "uid": "filemind-ec2",
  "title": "FileMind — EC2",
  "schemaVersion": 39,
  "refresh": "15s",
  "time": {"from": "now-15m", "to": "now"},
  "panels": [
    {
      "id": 1,
      "title": "Uso de CPU (%)",
      "type": "timeseries",
      "datasource": {"type": "prometheus", "uid": "filemind-prometheus"},
      "gridPos": {"h": 9, "w": 12, "x": 0, "y": 0},
      "targets": [{"refId": "A", "expr": "100 * (1 - avg(rate(node_cpu_seconds_total{mode=\"idle\"}[1m])))"}]
    },
    {
      "id": 2,
      "title": "Uso de RAM (%)",
      "type": "timeseries",
      "datasource": {"type": "prometheus", "uid": "filemind-prometheus"},
      "gridPos": {"h": 9, "w": 12, "x": 12, "y": 0},
      "targets": [{"refId": "A", "expr": "100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)"}]
    }
  ]
}
JSON

if [[ ! -s /etc/filemind/grafana.env ]]; then
    (
        umask 077
        python3 -c 'import secrets; print("GF_SECURITY_ADMIN_PASSWORD=" + secrets.token_urlsafe(32))' \
            > /etc/filemind/grafana.env
    )
fi

for servico in filemind-node-exporter filemind-prometheus filemind-grafana; do
    if docker container inspect "$servico" >/dev/null 2>&1; then
        docker container rm -f "$servico" >/dev/null
    fi
done

docker run -d --restart unless-stopped --name filemind-node-exporter \
    --network host --pid host \
    quay.io/prometheus/node-exporter:latest \
    --web.listen-address=127.0.0.1:9100

docker run -d --restart unless-stopped --name filemind-prometheus \
    --network host \
    --volume "$monitoramento/prometheus.yml:/etc/prometheus/prometheus.yml:ro" \
    --volume filemind-prometheus:/prometheus \
    prom/prometheus:latest \
    --config.file=/etc/prometheus/prometheus.yml \
    --storage.tsdb.path=/prometheus --storage.tsdb.retention.time=3d \
    --web.listen-address=127.0.0.1:9090

docker run -d --restart unless-stopped --name filemind-grafana \
    --network host --env-file /etc/filemind/grafana.env \
    --env GF_SERVER_HTTP_ADDR=127.0.0.1 \
    --env GF_AUTH_ANONYMOUS_ENABLED=true --env GF_AUTH_ANONYMOUS_ORG_ROLE=Viewer \
    --volume filemind-grafana:/var/lib/grafana \
    --volume "$monitoramento/datasources:/etc/grafana/provisioning/datasources:ro" \
    --volume "$monitoramento/dashboards:/etc/grafana/provisioning/dashboards:ro" \
    --volume "$monitoramento/filemind.json:/var/lib/grafana/painel-filemind/filemind.json:ro" \
    grafana/grafana:latest
