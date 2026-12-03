#!/usr/bin/env bash
set -euo pipefail

export AWS_DEFAULT_REGION=us-east-2
export AWS_PAGER=''
pilha=filemind-demo
parametro=/filemind/demo/openrouter-api-key
cd -- "$(dirname -- "$0")"

plano=$(aws freetier get-account-plan-state --region us-east-1 \
    --query '[accountPlanType,accountPlanStatus]' --output text)
if [[ "$plano" != $'FREE\tACTIVE' ]]; then
    printf 'O plano esperado era FREE ACTIVE. Estado retornado: %s\n' "$plano" >&2
    exit 1
fi

preparar_mudanca() {
    aws cloudformation describe-stacks --stack-name "$pilha" \
        --query 'Stacks[0].Parameters' --output json > parametros-atuais.json
    jq -e 'all(.[] | select(.ParameterKey == "ChaveSsh" or .ParameterKey == "OrigemSsh"); .ParameterValue == "")' \
        parametros-atuais.json > /dev/null
    bucket=$(jq -er '.[] | select(.ParameterKey == "ArtefatosBucket") | .ParameterValue' parametros-atuais.json)
    zip_anterior=$(jq -er '.[] | select(.ParameterKey == "RagZip") | .ParameterValue' parametros-atuais.json)
    versao=$(sha256sum infra.yaml openrouter_proxy.py instalar-openrouter.sh atualizar-openrouter.sh rag/filemind_rag/*.py \
        | sha256sum | cut -c1-16)
    prefixo="filemind/openrouter-$versao"
    zip_novo="$prefixo/lambda.zip"

    temporario=$(mktemp -d)
    trap 'rm -rf -- "$temporario"' EXIT
    aws s3 cp "s3://$bucket/$zip_anterior" "$temporario/anterior.zip" --only-show-errors
    unzip -q "$temporario/anterior.zip" -d "$temporario/pacote"
    cp rag/filemind_rag/*.py "$temporario/pacote/filemind_rag/"
    # A dependência condicional do psycopg precisa estar no zip para o Python 3.12 da Lambda.
    python3 -m pip --disable-pip-version-check install --no-deps --only-binary=:all: \
        --target "$temporario/pacote" 'typing-extensions==4.15.0'
    (cd "$temporario/pacote" && zip -qr "$temporario/lambda.zip" .)
    aws s3 cp "$temporario/lambda.zip" "s3://$bucket/$zip_novo" --only-show-errors
    for arquivo in openrouter_proxy.py instalar-openrouter.sh; do
        aws s3 cp "$arquivo" "s3://$bucket/$prefixo/$arquivo" --only-show-errors
    done

    jq --arg zip "$zip_novo" --arg parametro "$parametro" '
        map(select(.ParameterKey != "RagZip" and .ParameterKey != "OpenRouterParameterName")
            | {ParameterKey, UsePreviousValue: true})
        + [{ParameterKey: "RagZip", ParameterValue: $zip},
           {ParameterKey: "OpenRouterParameterName", ParameterValue: $parametro}]
    ' parametros-atuais.json > parametros-novos.json

    mudanca="filemind-openrouter-$versao-$(date +%s)"
    aws cloudformation create-change-set --stack-name "$pilha" --change-set-name "$mudanca" \
        --change-set-type UPDATE --template-body file://infra.yaml --capabilities CAPABILITY_IAM \
        --parameters file://parametros-novos.json --query Id --output text > change-set-id.txt
    if ! aws cloudformation wait change-set-create-complete --stack-name "$pilha" --change-set-name "$mudanca"; then
        aws cloudformation describe-change-set --stack-name "$pilha" --change-set-name "$mudanca" \
            --query '[Status,StatusReason]' --output text
        exit 1
    fi
    aws cloudformation describe-change-set --stack-name "$pilha" --change-set-name "$mudanca" \
        --query 'Changes[].ResourceChange.{Recurso:LogicalResourceId,Acao:Action,Substituicao:Replacement}' \
        --output json > recursos-da-mudanca.json
    cat recursos-da-mudanca.json
    jq -e 'length > 0 and all(.[];
        (.Acao == "Modify" and .Substituicao == "False") and
        (.Recurso == "GrupoEc2" or .Recurso == "PapelEc2" or .Recurso == "Indexar" or .Recurso == "Perguntar"))' \
        recursos-da-mudanca.json > /dev/null
    printf '%s\n' "$bucket" "$prefixo" > artefatos-preparados.txt
}

if [[ ${1:-} == '--aplicar-preparado' ]]; then
    mudanca=$(<change-set-id.txt)
    { read -r bucket; read -r prefixo; } < artefatos-preparados.txt
else
    preparar_mudanca
fi

tipo=$(aws ssm describe-parameters \
    --parameter-filters "Key=Name,Option=Equals,Values=$parametro" \
    --query 'Parameters[0].[Type,Tier]' --output text)
if [[ "$tipo" != $'SecureString\tStandard' ]]; then
    printf 'Mudança preparada. Aguardando o parâmetro SecureString Standard %s.\n' "$parametro"
    exit 0
fi

aws cloudformation execute-change-set --stack-name "$pilha" --change-set-name "$mudanca"
aws cloudformation wait stack-update-complete --stack-name "$pilha"
aws cloudformation describe-stacks --stack-name "$pilha" --query 'Stacks[0].StackStatus' --output text

instancia=$(aws cloudformation describe-stack-resource --stack-name "$pilha" --logical-resource-id Servidor \
    --query 'StackResourceDetail.PhysicalResourceId' --output text)
ip_privado=$(aws cloudformation describe-stacks --stack-name "$pilha" \
    --query 'Stacks[0].Outputs[?OutputKey==`ServidorIpPrivado`].OutputValue | [0]' --output text)
[[ "$ip_privado" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]
base="s3://$bucket/$prefixo"
comandos=$(jq -nc --arg base "$base" --arg ip "$ip_privado" --arg parametro "$parametro" '
    {commands: ["set -eu", "export AWS_DEFAULT_REGION=us-east-2",
        ("aws s3 cp \("\($base)/instalar-openrouter.sh" | @sh) /opt/filemind/instalar-openrouter.sh --only-show-errors"),
        ("bash /opt/filemind/instalar-openrouter.sh us-east-2 \($ip | @sh) \($parametro | @sh) \("\($base)/openrouter_proxy.py" | @sh)")]}
')
comando=$(aws ssm send-command --instance-ids "$instancia" --document-name AWS-RunShellScript \
    --comment 'FileMind: instalar ponte OpenRouter na VPC' --parameters "$comandos" \
    --query 'Command.CommandId' --output text)
printf '%s\n' "$comando" > ssm-comando.txt
if ! aws ssm wait command-executed --command-id "$comando" --instance-id "$instancia"; then
    aws ssm get-command-invocation --command-id "$comando" --instance-id "$instancia" \
        --query '[Status,StandardOutputContent,StandardErrorContent]' --output text
    exit 1
fi
aws ssm get-command-invocation --command-id "$comando" --instance-id "$instancia" \
    --query '[Status,StandardOutputContent]' --output text
