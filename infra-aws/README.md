# Como recriar o FileMind na AWS

Estes são os scripts que montaram o FileMind na AWS para a apresentação de Computação em Nuvem (02/12/2026), na ordem em que rodaram. A versão com monitoramento separado foi testada pela tela, com upload pelo botão, perguntas e Grafana, em 03/12/2026. **O roteiro inteiro, numa conta vazia, ainda não foi rodado.** Na primeira vez, espere ajustar alguma coisa.

Tudo roda no **CloudShell** do console da AWS, na região **Estados Unidos (Ohio), us-east-2**. O único passo fora dele é o empacotamento, feito no computador de quem tem acesso aos repositórios.

## O que é montado

- **Pilha CloudFormation `filemind-demo`** (`infra.yaml`):
  - VPC própria;
  - EC2 com o backend Java, o frontend no nginx e a ponte privada para a OpenRouter;
  - RDS PostgreSQL 16 com pgvector, privado e cifrado;
  - bucket S3 dos documentos e senha do banco no Secrets Manager;
  - **duas funções Lambda**: `indexar`, disparada quando um `.md` chega no S3, e `perguntar`, chamada pelo chat.
- **Os módulos do RAG:** os 9 módulos Python do `filemind-rag` (chunker, indexador, consulta, provedores etc.) vão empacotados dentro dessas duas Lambdas.
- **Fora da pilha:**
  - bucket `filemind-release-<conta>-us-east-2`, com os pacotes;
  - parâmetro `/filemind/demo/openrouter-api-key`, criado à mão;
  - gatilho do S3 para a `indexar`;
  - EC2 de monitoramento `filemind-monitor`.
- **Monitoramento:** roda numa EC2 separada da aplicação. O Prometheus coleta o node_exporter da EC2 da aplicação pela rede privada. O Grafana mostra essas métricas e também as das Lambdas e do RDS, lidas do CloudWatch por um papel IAM que só lê métricas.

## Antes de começar

1. Conta AWS no **plano gratuito com créditos**. Os scripts param se o plano não estiver FREE e ATIVO.
2. MFA ligado. Para o dia a dia, use um usuário IAM; deixe o root só para a cobrança.
3. Conta na [OpenRouter](https://openrouter.ai) com uma chave de limite baixo, por exemplo US$ 1. **Nunca coloque a chave em arquivo, commit ou chat.**
4. Os repositórios `filemind-backend`, `filemind-frontend` e `filemind-rag` clonados ao lado deste, com Git, Python 3 e Node instalados.

## 0. Empacotar (no seu computador)

```
python infra-aws/empacotar.py
```

Ele usa a versão commitada de cada repositório e gera `infra-aws/filemind-aws-recriar.zip`. Os arquivos gerados ficam fora do Git, pelo `.gitignore`. No CloudShell, use **Ações > Carregar arquivo**, envie o zip e rode `unzip filemind-aws-recriar.zip`.

## 1. Pilha (uns 15 minutos, por causa do RDS)

```
cd ~/etapa1-pilha && bash subir-aws.sh us-east-2 m7i-flex.large
```

A m7i-flex.large foi escolhida quando o plano era rodar o Ollama na EC2, o que depois deixou de ser usado. Vale testar uma máquina menor.

## 2. Instalar backend, frontend e Prometheus na EC2 (uns 10 minutos)

```
saida(){ aws cloudformation describe-stacks --stack-name filemind-demo --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
bucket=filemind-release-$(aws sts get-caller-identity --query Account --output text)-us-east-2
linha="aws s3 cp s3://$bucket/instalar-host.sh /tmp/instalar-host.sh --only-show-errors && sudo -H bash /tmp/instalar-host.sh $bucket $(saida DocumentosBucket) $(saida BancoEndpoint) $(saida BancoSecret) $(saida PerguntarNome) us-east-2"
aws ssm send-command --instance-ids $(saida ServidorId) --document-name AWS-RunShellScript --comment filemind-instalar-host --parameters "$(jq -cn --arg c "$linha" '{commands:[$c],executionTimeout:["1500"]}')" --query Command.CommandId --output text
```

Para acompanhar: **Systems Manager > Run Command > Histórico de comandos**.

## 3. Gatilho do S3 para a Lambda `indexar`

```
saida(){ aws cloudformation describe-stacks --stack-name filemind-demo --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
aws s3api put-bucket-notification-configuration --bucket $(saida DocumentosBucket) --notification-configuration "$(jq -cn --arg f "$(saida IndexarArn)" '{LambdaFunctionConfigurations:[{Id:"filemind-indexar-markdown",LambdaFunctionArn:$f,Events:["s3:ObjectCreated:*"],Filter:{Key:{FilterRules:[{Name:"suffix",Value:".md"}]}}}]}')"
```

## 4. Chave da OpenRouter

No console, abra **Systems Manager > Parameter Store > Criar parâmetro** e preencha:
- nome `/filemind/demo/openrouter-api-key`;
- nível **Padrão**, tipo **SecureString**, chave KMS padrão;
- no valor, cole a chave.

## 5. Ponte para a OpenRouter e chat com GPT-4.1 Mini

```
cd ~/etapa2-openrouter && bash atualizar-openrouter.sh
```

Este script:
- atualiza a pilha para o `infra.yaml` final;
- troca o código das Lambdas;
- instala na EC2 a ponte que só aceita rotas com retenção zero de dados (ZDR).

## 6. Abrir para a apresentação e subir o monitor

Use o IP público da rede de onde vão acessar (mostrado em https://checkip.amazonaws.com):

```
cd ~/etapa3-acesso-monitor && python3 acesso-apresentacao.py abrir SEU_IP && python3 monitor-separado.py criar SEU_IP
```

- **FileMind:** `http://<ServidorIp>/`.
- **Grafana:** o endereço sai na última linha. Espere uns 2 minutos até ele subir; abre sem login, só para ver.
- **Porta 80 e porta 3000:** ficam liberadas só para esse IP. Não abra para `0.0.0.0/0`, porque a API ainda não tem autenticação (veja as pendências no fim).

## 7. Testar como na apresentação

**Num navegador normal**, nunca numa janela aberta por ferramenta de automação. Em 02/12, foi isso que travou o botão de upload na frente da turma.

1. Crie uma conta.
2. Clique em **Enviar Markdown** e suba os arquivos de [`demo/`](demo/).
3. Faça as perguntas abaixo e acompanhe o Grafana.

| Pergunta | Resposta esperada |
|---|---|
| Quantas vezes por dia a irrigação roda e em quais horários? | 3 vezes: 7h, 12h30 e 17h |
| Qual foi o orçamento aprovado para 2027 e qual fornecedor venceu? | R$ 48.500,00, AgroSense |
| Quem é o responsável por trocar os gotejadores e qual é o ramal dele? | Jonas, ramal 4130 (junta a ata e o manual) |
| O que fazer se encontrar praga na estufa? | Isolar na bancada 6, avisar a coordenadora, óleo de neem a 0,5% |
| Qual é a capital da França? | "Não encontrei informações relevantes" (não inventa) |

## Apagar tudo depois

```
python3 ~/etapa3-acesso-monitor/monitor-separado.py remover; for b in $(aws cloudformation describe-stack-resources --stack-name filemind-demo --query "StackResources[?ResourceType=='AWS::S3::Bucket'].PhysicalResourceId" --output text); do aws s3 rm s3://$b --recursive --quiet; done; aws cloudformation delete-stack --stack-name filemind-demo && echo APAGANDO_PILHA && aws cloudformation wait stack-delete-complete --stack-name filemind-demo && echo PILHA_APAGADA; aws s3 rb s3://filemind-release-$(aws sts get-caller-identity --query Account --output text)-us-east-2 --force && echo RELEASE_APAGADO; aws ssm delete-parameter --name /filemind/demo/openrouter-api-key && echo PARAMETRO_APAGADO
```

Depois, apague a chave na OpenRouter.

## Pendências para o PA IV

- **API sem autenticação:** dá para listar e apagar usuários e ler arquivos pelo ID (`UsuarioController`). É preciso corrigir antes de abrir o sistema para a internet.
- **Peças fora da pilha:** o monitor e o gatilho do S3 deveriam entrar no `infra.yaml`, para tudo subir com um comando só.
- **Passos 1 e 5 separados:** eles existem porque a integração com a OpenRouter veio depois. Dá para juntar tudo num `infra.yaml` só.
- **Custo:** com tudo ligado, a estimativa é de US$ 3 a 4 por dia dos créditos. Apague quando não estiver usando.
