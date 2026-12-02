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

Os três componentes de monitoramento ficam na EC2, a máquina virtual que hospeda a aplicação.

| Componente | O que faz |
| --- | --- |
| **Node Exporter** | Disponibiliza os números da máquina, como uso de CPU e memória. |
| **Prometheus** | Busca essas medições a cada 15 segundos e guarda o histórico. |
| **Grafana** | Consulta o Prometheus e desenha os gráficos no painel **FileMind — EC2**. |

Se a banca perguntar **o que significa UP**, o Prometheus conseguiu buscar métricas do alvo. Para verificar se a aplicação processa os documentos, usamos o fluxo de upload e as consultas com fonte. [Visão geral do Prometheus](https://prometheus.io/docs/introduction/overview/) · [Painéis do Grafana](https://grafana.com/docs/grafana/latest/fundamentals/dashboards-overview/)

## O que foi validado

No teste na AWS, o upload retornou HTTP 201, o Markdown foi indexado e duas perguntas retornaram HTTP 200 com respostas corretas e a indicação do arquivo. Na checagem do monitoramento, o alvo do Prometheus estava **UP** e os dois gráficos do Grafana tinham amostras. O [guia do MVP local](GUIA-APRESENTACAO-MVP.md) descreve a demo com Ollama.
