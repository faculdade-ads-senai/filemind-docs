"""Sobe uma EC2 separada so para o monitoramento do FileMind (Prometheus + Grafana).

Roda no CloudShell (us-east-2):
    python3 monitor-separado.py criar <ip-publico-da-rede>
    python3 monitor-separado.py remover

A EC2 de monitoramento coleta, pela rede privada da VPC, as metricas do node_exporter da EC2 da
aplicacao (via nginx no IP privado:9100) e le do CloudWatch as metricas das Lambdas e do RDS.
O Grafana dela fica na porta 3000, liberada so para o IP informado. Titulos so em ASCII: titulo de
painel com acento vai num cabecalho HTTP e a rede derruba a requisicao.
"""
import json
import pathlib
import subprocess
import sys
import time

REGIAO = 'us-east-2'
PILHA = 'filemind-demo'
NOME = 'filemind-monitor'
DESCRICAO = 'apresentacao FileMind 02/12'
POLITICA_LEITURA = {
    'Version': '2012-10-17',
    'Statement': [{'Effect': 'Allow', 'Resource': '*', 'Action': [
        'cloudwatch:GetMetricData', 'cloudwatch:GetMetricStatistics', 'cloudwatch:ListMetrics',
        'cloudwatch:DescribeAlarms', 'cloudwatch:DescribeAlarmsForMetric', 'ec2:DescribeRegions',
        'ec2:DescribeInstances', 'ec2:DescribeTags', 'tag:GetResources']}]}
CONFIANCA = {'Version': '2012-10-17', 'Statement': [
    {'Effect': 'Allow', 'Principal': {'Service': 'ec2.amazonaws.com'}, 'Action': 'sts:AssumeRole'}]}

NGINX_NODE = r'''set -euo pipefail
conf=/etc/nginx/nginx.conf
[ -f "$conf.antes-apresentacao" ] || cp -p "$conf" "$conf.antes-apresentacao"
priv=$(ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1 | head -1)
python3 - "$conf" "$priv" <<'PY'
import sys
p, priv = sys.argv[1], sys.argv[2]
s = open(p).read()
if 'filemind-node-monitor' not in s:
    bloco = ('    # filemind-node-monitor\n'
             '    server {\n'
             '        listen ' + priv + ':9100;\n'
             '        location / {\n'
             '            proxy_pass http://127.0.0.1:9100;\n'
             '        }\n'
             '    }\n')
    i = s.rstrip().rfind('}')
    s = s[:i] + bloco + s[i:]
open(p, 'w').write(s)
PY
if ! nginx -t 2>/tmp/nginx-teste.log; then tail -5 /tmp/nginx-teste.log; exit 1; fi
systemctl reload nginx
sleep 1
echo "NODE=$(curl -s -o /dev/null -w '%{http_code}' http://$priv:9100/metrics)"
'''


def aws(*args, timeout=60):
    return subprocess.run(['aws', '--region', REGIAO, '--no-cli-pager', *args], check=True, text=True,
                          capture_output=True, timeout=timeout).stdout


def tolerar(erros, *args):
    try:
        return aws(*args)
    except subprocess.CalledProcessError as erro:
        if not any(e in erro.stderr for e in erros):
            raise
        return ''


def executar_na_ec2(instancia, script, nota):
    comando = aws('ssm', 'send-command', '--instance-ids', instancia, '--document-name', 'AWS-RunShellScript',
                  '--comment', nota, '--parameters', json.dumps({'commands': [script], 'executionTimeout': ['60']}),
                  '--query', 'Command.CommandId', '--output', 'text').strip()
    limite = time.monotonic() + 90
    while time.monotonic() < limite:
        time.sleep(2)
        try:
            r = json.loads(aws('ssm', 'get-command-invocation', '--command-id', comando, '--instance-id', instancia,
                               '--output', 'json'))
        except subprocess.CalledProcessError as erro:
            if 'InvocationDoesNotExist' in erro.stderr:
                continue
            raise
        if r['Status'] == 'Success':
            return r['StandardOutputContent'].strip()
        if r['Status'] not in ('Pending', 'InProgress', 'Delayed'):
            raise RuntimeError(r['Status'] + ' ' + (r['StandardErrorContent'] or r['StandardOutputContent'])[-600:])
    raise RuntimeError('SSM nao respondeu a tempo')


# ---------- painel ----------
DS_P = {'type': 'prometheus', 'uid': 'filemind-prometheus'}
DS_C = {'type': 'cloudwatch', 'uid': 'filemind-cloudwatch'}
_id = [0]


def painel(tipo, titulo, x, y, w, h, alvos, ds, unidade=None, extra=None, defaults=None):
    _id[0] += 1
    d = {'unit': unidade} if unidade else {}
    d.update(defaults or {})
    if tipo == 'timeseries':
        d.setdefault('custom', {'fillOpacity': 18, 'lineWidth': 2, 'showPoints': 'never'})
    p = {'id': _id[0], 'type': tipo, 'title': titulo, 'datasource': ds,
         'gridPos': {'x': x, 'y': y, 'w': w, 'h': h}, 'targets': alvos,
         'fieldConfig': {'defaults': d, 'overrides': []}}
    p.update(extra or {})
    return p


def prom(expr, legenda='', ref='A'):
    return {'refId': ref, 'datasource': DS_P, 'expr': expr, 'legendFormat': legenda}


def cw(ns, metrica, dim, valor, stat, rotulo, ref):
    return {'refId': ref, 'datasource': DS_C, 'queryMode': 'Metrics', 'region': 'default', 'namespace': ns,
            'metricName': metrica, 'dimensions': {dim: valor}, 'statistic': stat, 'period': '60',
            'metricQueryType': 0, 'metricEditorMode': 0, 'matchExact': True, 'id': '', 'expression': '',
            'label': rotulo}


def linha(titulo, y):
    _id[0] += 1
    return {'id': _id[0], 'type': 'row', 'title': titulo, 'collapsed': False, 'panels': [],
            'gridPos': {'x': 0, 'y': y, 'w': 24, 'h': 1}}


LIMIARES = {'thresholds': {'mode': 'absolute', 'steps': [
    {'color': 'green', 'value': None}, {'color': 'orange', 'value': 70}, {'color': 'red', 'value': 90}]}}
STAT = {'options': {'reduceOptions': {'calcs': ['lastNotNull'], 'fields': '', 'values': False},
                    'colorMode': 'value', 'graphMode': 'area', 'textMode': 'auto'}}
AZUL = {'color': {'mode': 'fixed', 'fixedColor': '#5794F2'}}
CPU = '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[1m])))'
RAM = '100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)'
DISCO = ('max(100 * (1 - node_filesystem_avail_bytes{fstype=~"xfs|ext4"} '
         '/ node_filesystem_size_bytes{fstype=~"xfs|ext4"}))')


def montar_painel(lambdas, rds):
    porcento = dict(LIMIARES, min=0, max=100, decimals=1)
    p = [linha('EC2 da aplicacao - coletado pela rede privada (Prometheus)', 0)]
    p.append(painel('stat', 'Servidor da aplicacao', 0, 1, 4, 5, [prom('up{job="filemind-ec2"}')], DS_P,
                    defaults={'mappings': [{'type': 'value', 'options': {
                        '1': {'text': 'ONLINE', 'color': 'green', 'index': 0},
                        '0': {'text': 'FORA DO AR', 'color': 'red', 'index': 1}}}]},
                    extra={'options': dict(STAT['options'], graphMode='none', colorMode='background')}))
    p.append(painel('stat', 'Tempo ligado', 4, 1, 4, 5, [prom('node_time_seconds - node_boot_time_seconds')],
                    DS_P, 'dtdurations', defaults=AZUL, extra=dict(STAT, options=dict(STAT['options'], graphMode='none'))))
    p.append(painel('gauge', 'CPU agora (%)', 8, 1, 4, 5, [prom(CPU)], DS_P, 'percent', defaults=porcento))
    p.append(painel('gauge', 'RAM agora (%)', 12, 1, 4, 5, [prom(RAM)], DS_P, 'percent', defaults=porcento))
    p.append(painel('gauge', 'Disco usado (%)', 16, 1, 4, 5, [prom(DISCO)], DS_P, 'percent', defaults=porcento))
    p.append(painel('stat', 'Processos ativos', 20, 1, 4, 5, [prom('node_procs_running')], DS_P, defaults=AZUL, extra=STAT))
    p.append(painel('timeseries', 'Uso de CPU (%)', 0, 6, 12, 8, [prom(CPU, 'CPU')], DS_P, 'percent'))
    p.append(painel('timeseries', 'Uso de RAM (%)', 12, 6, 12, 8, [prom(RAM, 'RAM')], DS_P, 'percent'))
    rede = '{device=~"en.*|eth.*"}[1m]'
    p.append(painel('timeseries', 'Rede (trafego)', 0, 14, 8, 8, [
        prom('sum(rate(node_network_receive_bytes_total' + rede + '))', 'recebido', 'A'),
        prom('sum(rate(node_network_transmit_bytes_total' + rede + '))', 'enviado', 'B')], DS_P, 'Bps'))
    disco = '{device=~"nvme[0-9]+n[0-9]+|xvd[a-z]+"}[1m]'
    p.append(painel('timeseries', 'Disco (leitura e escrita)', 8, 14, 8, 8, [
        prom('sum(rate(node_disk_read_bytes_total' + disco + '))', 'leitura', 'A'),
        prom('sum(rate(node_disk_written_bytes_total' + disco + '))', 'escrita', 'B')], DS_P, 'Bps'))
    p.append(painel('timeseries', 'Carga do sistema (load)', 16, 14, 8, 8, [
        prom('node_load1', '1 min', 'A'), prom('node_load5', '5 min', 'B')], DS_P))
    p.append(linha('Servicos gerenciados da AWS (CloudWatch)', 22))
    refs = 'ABCD'
    for i, (metrica, stat, titulo, unidade) in enumerate([
            ('Invocations', 'Sum', 'Lambdas - chamadas por minuto', None),
            ('Duration', 'Average', 'Lambdas - tempo medio (ms)', 'ms'),
            ('Errors', 'Sum', 'Lambdas - erros', None)]):
        alvos = [cw('AWS/Lambda', metrica, 'FunctionName', nome, stat, rotulo, refs[j])
                 for j, (rotulo, nome) in enumerate(lambdas)]
        p.append(painel('timeseries', titulo, 8 * i, 23, 8, 8, alvos, DS_C, unidade,
                        defaults={'custom': {'fillOpacity': 18, 'lineWidth': 2, 'showPoints': 'always',
                                             'spanNulls': True}}))
    if rds:
        for i, (metrica, stat, titulo, unidade) in enumerate([
                ('CPUUtilization', 'Average', 'Banco RDS - CPU (%)', 'percent'),
                ('DatabaseConnections', 'Average', 'Banco RDS - clientes conectados', None),
                ('FreeableMemory', 'Average', 'Banco RDS - RAM livre', 'bytes')]):
            p.append(painel('timeseries', titulo, 8 * i, 31, 8, 8,
                            [cw('AWS/RDS', metrica, 'DBInstanceIdentifier', rds, stat, 'postgres', 'A')], DS_C, unidade,
                            defaults={'custom': {'fillOpacity': 18, 'lineWidth': 2, 'showPoints': 'always',
                                                 'spanNulls': True}}))
    return {'uid': 'filemind-monitor', 'title': 'FileMind - Monitoramento', 'timezone': 'browser',
            'refresh': '5s', 'schemaVersion': 39, 'time': {'from': 'now-30m', 'to': 'now'}, 'panels': p}


def dados_user(ip_app, painel_json):
    return '''#!/bin/bash
set -euxo pipefail
dnf install -y docker
systemctl enable --now docker
m=/opt/monitor
mkdir -p $m/ds $m/db $m/painel
cat > $m/prometheus.yml <<'EOF'
global:
  scrape_interval: 15s
scrape_configs:
  - job_name: filemind-ec2
    static_configs:
      - targets: ['__APP__:9100']
EOF
cat > $m/ds/ds.yml <<'EOF'
apiVersion: 1
datasources:
  - name: Prometheus
    uid: filemind-prometheus
    type: prometheus
    access: proxy
    url: http://127.0.0.1:9090
    isDefault: true
    editable: false
  - name: CloudWatch
    uid: filemind-cloudwatch
    type: cloudwatch
    editable: false
    jsonData:
      authType: default
      defaultRegion: us-east-2
EOF
cat > $m/db/db.yml <<'EOF'
apiVersion: 1
providers:
  - name: FileMind
    folder: FileMind
    type: file
    options:
      path: /var/lib/grafana/painel
EOF
cat > $m/painel/filemind.json <<'EOF'
__PAINEL__
EOF
chmod -R a+rX $m
senha=$(openssl rand -hex 24)
docker run -d --restart unless-stopped --name prometheus --network host \\
  -v $m/prometheus.yml:/etc/prometheus/prometheus.yml:ro prom/prometheus:latest \\
  --config.file=/etc/prometheus/prometheus.yml --web.listen-address=127.0.0.1:9090 \\
  --storage.tsdb.retention.time=3d
docker run -d --restart unless-stopped --name grafana --network host \\
  -e GF_SECURITY_ADMIN_PASSWORD=$senha -e GF_AUTH_ANONYMOUS_ENABLED=true \\
  -e GF_AUTH_ANONYMOUS_ORG_ROLE=Viewer -e GF_USERS_DEFAULT_THEME=dark \\
  -e GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH=/var/lib/grafana/painel/filemind.json \\
  -v $m/ds:/etc/grafana/provisioning/datasources:ro -v $m/db:/etc/grafana/provisioning/dashboards:ro \\
  -v $m/painel:/var/lib/grafana/painel:ro grafana/grafana:latest
'''.replace('__APP__', ip_app).replace('__PAINEL__', json.dumps(painel_json, separators=(',', ':')))


def recursos():
    itens = json.loads(aws('cloudformation', 'describe-stack-resources', '--stack-name', PILHA, '--query',
                           'StackResources[].[LogicalResourceId,PhysicalResourceId,ResourceType]', '--output', 'json'))
    return {l: (f, t) for l, f, t in itens}


def criar(ip):
    r = recursos()
    vpc, subrede, grupo_app, servidor = r['Rede'][0], r['SubRedePublica'][0], r['GrupoEc2'][0], r['Servidor'][0]
    lambdas = sorted((f.split('-')[-1], f) for f, t in r.values() if t == 'AWS::Lambda::Function')
    rds = next((f for f, t in r.values() if t == 'AWS::RDS::DBInstance'), None)
    ip_app = aws('ec2', 'describe-instances', '--instance-ids', servidor, '--query',
                 'Reservations[0].Instances[0].PrivateIpAddress', '--output', 'text').strip()
    print('FM_MON_RECURSOS app=%s lambdas=%s rds=%s' % (ip_app, [n for n, _ in lambdas], rds), flush=True)

    print('FM_MON_NGINX', executar_na_ec2(servidor, NGINX_NODE, 'FileMind: node_exporter para o monitor'), flush=True)

    tolerar(['EntityAlreadyExists'], 'iam', 'create-role', '--role-name', NOME,
            '--assume-role-policy-document', json.dumps(CONFIANCA))
    aws('iam', 'attach-role-policy', '--role-name', NOME, '--policy-arn',
        'arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore')
    aws('iam', 'put-role-policy', '--role-name', NOME, '--policy-name', 'leitura-metricas',
        '--policy-document', json.dumps(POLITICA_LEITURA))
    tolerar(['EntityAlreadyExists'], 'iam', 'create-instance-profile', '--instance-profile-name', NOME)
    tolerar(['LimitExceeded'], 'iam', 'add-role-to-instance-profile', '--instance-profile-name', NOME,
            '--role-name', NOME)

    grupo_mon = aws('ec2', 'describe-security-groups', '--filters', 'Name=group-name,Values=' + NOME,
                    'Name=vpc-id,Values=' + vpc, '--query', 'SecurityGroups[0].GroupId', '--output', 'text').strip()
    if grupo_mon in ('', 'None'):
        grupo_mon = aws('ec2', 'create-security-group', '--group-name', NOME, '--vpc-id', vpc, '--description',
                        'Grafana e Prometheus do FileMind', '--query', 'GroupId', '--output', 'text').strip()
    tolerar(['Duplicate'], 'ec2', 'authorize-security-group-ingress', '--group-id', grupo_mon, '--ip-permissions',
            json.dumps([{'IpProtocol': 'tcp', 'FromPort': 3000, 'ToPort': 3000,
                         'IpRanges': [{'CidrIp': ip + '/32', 'Description': DESCRICAO}]}]))
    tolerar(['Duplicate'], 'ec2', 'authorize-security-group-ingress', '--group-id', grupo_app, '--ip-permissions',
            json.dumps([{'IpProtocol': 'tcp', 'FromPort': 9100, 'ToPort': 9100,
                         'UserIdGroupPairs': [{'GroupId': grupo_mon, 'Description': 'node_exporter para o monitor'}]}]))

    existente = aws('ec2', 'describe-instances', '--filters', 'Name=tag:Name,Values=' + NOME,
                    'Name=instance-state-name,Values=pending,running', '--query',
                    'Reservations[].Instances[].InstanceId', '--output', 'text').split()
    if existente:
        instancia = existente[0]
    else:
        ami = aws('ssm', 'get-parameter', '--name',
                  '/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64',
                  '--query', 'Parameter.Value', '--output', 'text').strip()
        arquivo = pathlib.Path.home() / 'monitor-user-data.sh'
        arquivo.write_text(dados_user(ip_app, montar_painel(lambdas, rds)))
        for tentativa in range(12):
            try:
                instancia = aws('ec2', 'run-instances', '--image-id', ami, '--instance-type', 't3.small',
                                '--subnet-id', subrede, '--security-group-ids', grupo_mon,
                                '--associate-public-ip-address', '--iam-instance-profile', 'Name=' + NOME,
                                '--metadata-options', 'HttpTokens=required,HttpPutResponseHopLimit=2',
                                '--block-device-mappings',
                                '[{"DeviceName":"/dev/xvda","Ebs":{"VolumeSize":12,"VolumeType":"gp3","Encrypted":true,"DeleteOnTermination":true}}]',
                                '--user-data', 'file://' + str(arquivo),
                                '--tag-specifications',
                                'ResourceType=instance,Tags=[{Key=Name,Value=%s},{Key=projeto,Value=filemind}]' % NOME,
                                '--query', 'Instances[0].InstanceId', '--output', 'text').strip()
                break
            except subprocess.CalledProcessError as erro:
                if 'instance profile' not in erro.stderr.lower() or tentativa == 11:
                    raise
                time.sleep(5)
    aws('ec2', 'wait', 'instance-running', '--instance-ids', instancia, timeout=300)
    publico = aws('ec2', 'describe-instances', '--instance-ids', instancia, '--query',
                  'Reservations[0].Instances[0].PublicIpAddress', '--output', 'text').strip()
    print('FM_MON_CRIADO instancia=%s Grafana=http://%s:3000/' % (instancia, publico), flush=True)


def remover():
    r = recursos()
    vpc, grupo_app = r['Rede'][0], r['GrupoEc2'][0]
    ids = aws('ec2', 'describe-instances', '--filters', 'Name=tag:Name,Values=' + NOME,
              'Name=instance-state-name,Values=pending,running,stopping,stopped', '--query',
              'Reservations[].Instances[].InstanceId', '--output', 'text').split()
    if ids:
        aws('ec2', 'terminate-instances', '--instance-ids', *ids)
        aws('ec2', 'wait', 'instance-terminated', '--instance-ids', *ids, timeout=600)
    grupo_mon = aws('ec2', 'describe-security-groups', '--filters', 'Name=group-name,Values=' + NOME,
                    'Name=vpc-id,Values=' + vpc, '--query', 'SecurityGroups[0].GroupId', '--output', 'text').strip()
    if grupo_mon not in ('', 'None'):
        tolerar(['NotFound'], 'ec2', 'revoke-security-group-ingress', '--group-id', grupo_app, '--ip-permissions',
                json.dumps([{'IpProtocol': 'tcp', 'FromPort': 9100, 'ToPort': 9100,
                             'UserIdGroupPairs': [{'GroupId': grupo_mon}]}]))
        aws('ec2', 'delete-security-group', '--group-id', grupo_mon)
    tolerar(['NoSuchEntity'], 'iam', 'remove-role-from-instance-profile', '--instance-profile-name', NOME,
            '--role-name', NOME)
    tolerar(['NoSuchEntity'], 'iam', 'delete-instance-profile', '--instance-profile-name', NOME)
    tolerar(['NoSuchEntity'], 'iam', 'detach-role-policy', '--role-name', NOME, '--policy-arn',
            'arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore')
    tolerar(['NoSuchEntity'], 'iam', 'delete-role-policy', '--role-name', NOME, '--policy-name', 'leitura-metricas')
    tolerar(['NoSuchEntity'], 'iam', 'delete-role', '--role-name', NOME)
    print('FM_MON_REMOVIDO', ids, flush=True)


if __name__ == '__main__':
    try:
        if sys.argv[1] == 'criar':
            criar(sys.argv[2].strip())
        elif sys.argv[1] == 'remover':
            remover()
    except subprocess.CalledProcessError as erro:
        print('FM_MON_ERRO', ' '.join(erro.cmd[3:7]), (erro.stderr or '')[-700:], flush=True)
    except Exception as erro:
        print('FM_MON_ERRO', repr(erro)[-700:], flush=True)
