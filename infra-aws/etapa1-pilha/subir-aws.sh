#!/usr/bin/env bash
set -euo pipefail

regiao="$1"
tipo_ec2="$2"
classe_rds=db.t4g.micro
stack=filemind-demo

export AWS_PAGER=''
export AWS_DEFAULT_REGION="$regiao"

plano="$(aws freetier get-account-plan-state --region us-east-1)"
if ! python3 -c 'import json,sys; p=json.load(sys.stdin); print("Plano:",p["accountPlanType"],"| Status:",p["accountPlanStatus"],"| Crédito:",p["accountPlanRemainingCredits"]["amount"],"USD"); sys.exit(0 if p["accountPlanType"]=="FREE" and p["accountPlanStatus"]=="ACTIVE" and p["accountPlanRemainingCredits"]["amount"]>0 else 1)' <<< "$plano"; then
    echo 'Implantação interrompida. Esta execução exige plano gratuito ativo com crédito.' >&2
    exit 1
fi

elegivel="$(aws ec2 describe-instance-types --instance-types "$tipo_ec2" \
    --filters Name=free-tier-eligible,Values=true --query 'length(InstanceTypes)' --output text)"
if [[ "$elegivel" != 1 ]]; then
    echo "A AWS não confirmou a elegibilidade da instância $tipo_ec2." >&2
    exit 1
fi

versao_pg="$(
    aws rds describe-orderable-db-instance-options --engine postgres --db-instance-class "$classe_rds" \
        --query 'OrderableDBInstanceOptions[].EngineVersion' --output json \
    | python3 -c 'import json,re,sys; versoes={v for v in json.load(sys.stdin) if re.fullmatch(r"16\.\d+", v)}; print(max(versoes, key=lambda v: int(v.split(".")[1]), default=""))'
)"
if [[ -z "$versao_pg" ]]; then
    echo "PostgreSQL 16 com $classe_rds está indisponível em $regiao." >&2
    exit 1
fi
printf 'Região %s, EC2 %s e PostgreSQL %s (%s).\n' "$regiao" "$tipo_ec2" "$versao_pg" "$classe_rds"

temporario="$(mktemp -d)"
trap 'rm -rf -- "$temporario"' EXIT
unzip -q fontes.zip 'filemind-rag/*' -d "$temporario/fontes"
rag_src="$temporario/fontes/filemind-rag"
rag_pkg="$temporario/lambda"
mkdir "$rag_pkg"
cp -r "$rag_src/filemind_rag" "$rag_src/lambda_function.py" "$rag_pkg/"
python3 -m pip --disable-pip-version-check install \
    --platform manylinux_2_28_x86_64 --platform manylinux2014_x86_64 \
    --implementation cp --abi cp312 --python-version 3.12 --only-binary=:all: \
    --target "$rag_pkg" -r "$rag_src/requirements.txt" 'typing-extensions==4.15.0'
python3 -m zipfile -c "$temporario/rag.zip" "$rag_pkg"/*
rag_chave="lambda/rag-$(sha256sum "$temporario/rag.zip" | cut -c1-16).zip"

conta="$(aws sts get-caller-identity --query Account --output text)"
bucket="filemind-release-$conta-$regiao"
if ! aws s3api head-bucket --bucket "$bucket" --expected-bucket-owner "$conta" >/dev/null 2>&1; then
    if [[ "$regiao" == us-east-1 ]]; then
        aws s3api create-bucket --bucket "$bucket" >/dev/null
    else
        aws s3api create-bucket --bucket "$bucket" \
            --create-bucket-configuration "LocationConstraint=$regiao" >/dev/null
    fi
fi

aws s3api put-public-access-block --bucket "$bucket" --expected-bucket-owner "$conta" \
    --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

for artefato in fontes.zip frontend.zip ponte-lambda.py instalar-host.sh; do
    aws s3 cp "$artefato" "s3://$bucket/$artefato" --only-show-errors
done
aws s3 cp "$temporario/rag.zip" "s3://$bucket/$rag_chave" --only-show-errors

aws cloudformation deploy \
    --stack-name "$stack" --template-file infra.yaml \
    --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset \
    --tags Projeto=FileMind Ambiente=Apresentacao \
    --parameter-overrides \
    "ArtefatosBucket=$bucket" "RagZip=$rag_chave" "TipoEc2=$tipo_ec2" \
    "ClasseRds=$classe_rds" "VersaoPostgres=$versao_pg"
