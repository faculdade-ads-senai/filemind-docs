# FileMind na AWS

O FileMind guarda arquivos Markdown e responde perguntas com indicação da fonte. A interface demonstrada no notebook usa o ambiente local. A implantação na AWS foi validada separadamente com documentos sintéticos.

## Do upload à resposta

~~~mermaid
flowchart TD
    App[Aplicação na EC2]
    S3[S3 com arquivos Markdown]
    Indexar[Lambda de indexação]
    Consultar[Lambda de consulta]
    Banco[Amazon RDS PostgreSQL com pgvector]
    Ponte[Ponte privada na EC2]
    OpenRouter[OpenRouter]

    App -->|salva o arquivo| S3
    App -->|registra metadados| Banco
    S3 -->|evento de criação| Indexar
    App -->|encaminha a pergunta| Consultar
    Indexar -->|grava trechos e vetores| Banco
    Consultar -->|busca trechos| Banco
    Indexar --> Ponte
    Consultar --> Ponte
    Ponte -->|HTTPS| OpenRouter
~~~

1. **Upload.** O backend Java grava o Markdown no S3 e registra os metadados no PostgreSQL. O envio pode terminar enquanto o arquivo ainda está na fila.
2. **Indexação.** O evento do S3 dispara a primeira Lambda. Ela divide o Markdown em trechos, usa o BGE-M3 para transformar cada trecho em um vetor de 1.024 números e grava os vetores no pgvector. Quando termina, o arquivo aparece como **Pronto**.
3. **Consulta.** A segunda Lambda transforma a pergunta em um vetor e busca os trechos mais parecidos. A pergunta e os trechos recuperados vão para o GPT‑4.1 Mini, que gera a resposta. A interface mostra a resposta e os arquivos usados como fonte.

A ponte privada na EC2 envia as chamadas de IA à OpenRouter. Ela restringe a inferência a rotas com **ZDR estrito** (retenção zero de dados). O S3 e o RDS ficam privados. Para estudar a troca de provedor, procure `config.py` e `provedores.py` no `filemind-rag`. O modo padrão usa Ollama e a implantação ativa o adaptador da OpenRouter. [Política ZDR da OpenRouter](https://openrouter.ai/docs/guides/features/zdr)

## Prometheus e Grafana

O monitoramento roda numa **EC2 separada** (`filemind-monitor`). Se a máquina da aplicação cair, o painel continua no ar e mostra o servidor como "FORA DO AR". Um monitor dentro da própria máquina monitorada cairia junto com ela.

| Componente | Onde fica | O que faz |
| --- | --- | --- |
| **Node Exporter** | EC2 da aplicação | Disponibiliza os números da máquina: CPU, memória, disco, rede e carga. A porta só aceita conexões do grupo de segurança do monitor. |
| **Prometheus** | EC2 do monitor | Busca essas medições pela rede privada da VPC a cada 15 segundos e guarda o histórico. |
| **CloudWatch** | Serviço da AWS | Guarda as métricas das Lambdas (chamadas, tempo e erros) e do RDS (CPU, conexões e memória livre). |
| **Grafana** | EC2 do monitor | Junta o Prometheus e o CloudWatch no painel **FileMind - Monitoramento**. Usa um papel IAM que só lê métricas. |

As Lambdas e o RDS aparecem com 1 a 3 minutos de atraso, que é o intervalo do CloudWatch. A EC2 aparece em até 30 segundos.

Se a banca perguntar **o que significa UP**: o Prometheus conseguiu buscar métricas do alvo. [Visão geral do Prometheus](https://prometheus.io/docs/introduction/overview/) · [Painéis do Grafana](https://grafana.com/docs/grafana/latest/fundamentals/dashboards-overview/)

## O que foi validado

Em 03/12/2026 o ambiente foi testado pela tela, num navegador normal:
- o upload pelo botão **Enviar Markdown** funcionou;
- as perguntas responderam certo, com a fonte;
- a pergunta fora do conteúdo devolveu "não encontrei";
- o Grafana do monitor mostrou a EC2, as Lambdas e o RDS reagindo.

Para recriar tudo, veja [infra-aws/README.md](../infra-aws/README.md). O [guia do MVP local](GUIA-APRESENTACAO-MVP.md) descreve a demo com Ollama.
