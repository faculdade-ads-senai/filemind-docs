# FileMind — Documentação

Documentação compartilhada do projeto acadêmico FileMind.

## Conteúdo atual

- [Protótipo do banco de dados do MVP](banco-de-dados/README.md)
- [SQL de referência do protótipo](banco-de-dados/prototipo-mvp.sql)
- [Modelagem do banco para o escopo atual](banco-de-dados/MODELAGEM-MVP.md)
- [Modelo físico de referência](banco-de-dados/modelo-fisico-mvp.sql)
- [Escopo e regras de negócio do MVP](regras-de-negocio/ESCOPO-MVP.md)
- [Arquitetura do RAG do MVP](rag/ARQUITETURA-RAG-MVP.md)
- [Guia da apresentação do MVP (PA III, 26/11/2026)](apresentacao/GUIA-APRESENTACAO-MVP.md)
- [Implantação na AWS e monitoramento](apresentacao/ARQUITETURA-NUVEM.md)
- [Como recriar o FileMind na AWS (scripts e passo a passo)](infra-aws/README.md)
- [Ambiente local: como rodar o MVP inteiro numa máquina](ambiente-local/README.md)

## Repositórios do projeto

- `filemind-backend`: API Java/Spring Boot (usuários, login, arquivos e armazenamento);
- `filemind-frontend`: aplicação web em React;
- `filemind-rag`: serviço Python de indexação e perguntas com fontes, preparado para AWS Lambda;
- `filemind-docs`: documentação transversal do projeto (este repositório).

O código ativo deve permanecer nos repositórios de implementação. Este repositório registra decisões, modelos e orientações compartilhadas pelo grupo.
