#!/usr/bin/env bash
set -euo pipefail

regiao=$1
ip_privado=$2
parametro=$3
origem_proxy=$4
export AWS_DEFAULT_REGION="$regiao"

install -d -m 0755 /etc/filemind
aws s3 cp "$origem_proxy" /opt/filemind/openrouter_proxy.py --only-show-errors
chmod 0644 /opt/filemind/openrouter_proxy.py
cat > /etc/filemind/openrouter.env <<EOF
AWS_DEFAULT_REGION=$regiao
FILEMIND_OPENROUTER_BIND=$ip_privado
FILEMIND_OPENROUTER_PARAMETER=$parametro
EOF

cat > /etc/systemd/system/filemind-openrouter.service <<'EOF'
[Unit]
Description=Ponte privada do FileMind para OpenRouter
Wants=network-online.target
After=network-online.target

[Service]
DynamicUser=yes
NoNewPrivileges=yes
EnvironmentFile=/etc/filemind/openrouter.env
ExecStart=/opt/filemind/venv/bin/python /opt/filemind/openrouter_proxy.py
Restart=on-failure
RestartSec=5s

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable filemind-openrouter.service
systemctl restart filemind-openrouter.service

for tentativa in {1..20}; do
    if curl --silent --fail --max-time 2 "http://$ip_privado:8082/saude" > /dev/null; then
        printf '%s\n' 'Ponte OpenRouter pronta na rede privada.'
        exit 0
    fi
    sleep 2
done
systemctl show filemind-openrouter.service --property=ActiveState,SubState,ExecMainStatus
journalctl --unit=filemind-openrouter.service --lines=10 --no-pager
exit 1
