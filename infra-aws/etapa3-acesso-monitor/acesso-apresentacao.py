"""Abre ou fecha o acesso direto ao FileMind e ao Grafana na EC2, so para a apresentacao.

Roda no CloudShell (us-east-2):
    python3 acesso-apresentacao.py abrir <ip-publico-da-rede>
    python3 acesso-apresentacao.py fechar

abrir: na EC2, o nginx passa a ouvir tambem na porta 80 (FileMind) e na porta 3000 do IP privado
(repassando ao Grafana, que continua preso em 127.0.0.1:3000); no grupo de seguranca, libera 80 e
3000 so para o IP informado (/32). fechar: desfaz as duas coisas.
"""
import json
import subprocess
import sys
import time

REGIAO = 'us-east-2'
PILHA = 'filemind-demo'
DESCRICAO = 'apresentacao FileMind 02/12'
PORTAS = (80, 3000)

ABRIR_EC2 = r'''set -euo pipefail
conf=/etc/nginx/nginx.conf
[ -f "$conf.antes-apresentacao" ] || cp -p "$conf" "$conf.antes-apresentacao"
priv=$(ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1 | head -1)
python3 - "$conf" "$priv" <<'PY'
import sys
p, priv = sys.argv[1], sys.argv[2]
s = open(p).read()
if 'listen 80;' not in s:
    s = s.replace('listen 127.0.0.1:8081;', 'listen 127.0.0.1:8081;\n        listen 80;', 1)
if 'filemind-grafana-publico' not in s:
    bloco = ('    # filemind-grafana-publico\n'
             '    server {\n'
             '        listen ' + priv + ':3000;\n'
             '        location / {\n'
             '            proxy_set_header Host $http_host;\n'
             '            proxy_pass http://127.0.0.1:3000;\n'
             '        }\n'
             '    }\n')
    i = s.rstrip().rfind('}')
    s = s[:i] + bloco + s[i:]
open(p, 'w').write(s)
PY
if ! nginx -t 2>/tmp/nginx-teste.log; then cp -p "$conf.antes-apresentacao" "$conf"; tail -5 /tmp/nginx-teste.log; exit 1; fi
systemctl reload nginx
sleep 2
echo "FRONT=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:80/)"
echo "GRAFANA=$(curl -s -o /dev/null -w '%{http_code}' http://$priv:3000/api/health)"
'''

FECHAR_EC2 = r'''set -euo pipefail
conf=/etc/nginx/nginx.conf
if [ -f "$conf.antes-apresentacao" ]; then
    cp -p "$conf.antes-apresentacao" "$conf"
    nginx -t
    systemctl reload nginx
    rm -f "$conf.antes-apresentacao"
fi
echo NGINX_RESTAURADO
'''


def aws(*args):
    return subprocess.run(['aws', '--region', REGIAO, '--no-cli-pager', *args], check=True, text=True,
                          capture_output=True, timeout=40).stdout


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


def main():
    modo = sys.argv[1]
    grupo = aws('cloudformation', 'describe-stack-resource', '--stack-name', PILHA, '--logical-resource-id', 'GrupoEc2',
                '--query', 'StackResourceDetail.PhysicalResourceId', '--output', 'text').strip()
    achadas = json.loads(aws('ec2', 'describe-instances', '--filters', 'Name=instance.group-id,Values=' + grupo,
                             'Name=instance-state-name,Values=running', '--query',
                             'Reservations[].Instances[].[InstanceId,PublicIpAddress]', '--output', 'json'))
    if len(achadas) != 1:
        raise RuntimeError('Esperava uma EC2 do FileMind, achei %d' % len(achadas))
    instancia, publico = achadas[0]
    if modo == 'abrir':
        origem = sys.argv[2].strip() + '/32'
        print('FM_ACESSO_EC2', executar_na_ec2(instancia, ABRIR_EC2, 'FileMind: abrir acesso da apresentacao').replace('\n', ' '), flush=True)
        for porta in PORTAS:
            regra = [{'IpProtocol': 'tcp', 'FromPort': porta, 'ToPort': porta,
                      'IpRanges': [{'CidrIp': origem, 'Description': DESCRICAO}]}]
            try:
                aws('ec2', 'authorize-security-group-ingress', '--group-id', grupo, '--ip-permissions', json.dumps(regra))
            except subprocess.CalledProcessError as erro:
                if 'Duplicate' not in erro.stderr:
                    raise
        print('FM_ACESSO_ABERTO origem=%s FileMind=http://%s/ Grafana=http://%s:3000/' % (origem, publico, publico), flush=True)
    elif modo == 'fechar':
        regras = json.loads(aws('ec2', 'describe-security-groups', '--group-ids', grupo, '--query',
                                'SecurityGroups[0].IpPermissions', '--output', 'json'))
        remover = [r for r in regras if r.get('FromPort') in PORTAS and r.get('IpRanges')]
        for r in remover:
            aws('ec2', 'revoke-security-group-ingress', '--group-id', grupo, '--ip-permissions',
                json.dumps([{'IpProtocol': r['IpProtocol'], 'FromPort': r['FromPort'], 'ToPort': r['ToPort'],
                             'IpRanges': [{'CidrIp': x['CidrIp']} for x in r['IpRanges']]}]))
        print('FM_ACESSO_EC2', executar_na_ec2(instancia, FECHAR_EC2, 'FileMind: fechar acesso da apresentacao'), flush=True)
        print('FM_ACESSO_FECHADO regras_removidas=%d' % len(remover), flush=True)


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as erro:
        print('FM_ACESSO_ERRO', (erro.stderr or '')[-600:], flush=True)
    except Exception as erro:
        print('FM_ACESSO_ERRO', erro, flush=True)
