"""Gera o pacote para subir o FileMind na AWS a partir dos repositorios do grupo.

Uso (no computador de quem tem acesso aos 3 repositorios de codigo):
    python empacotar.py [pasta-com-os-repositorios]

A pasta padrao e a que contem este repositorio de documentacao, com os clones
filemind-backend, filemind-frontend e filemind-rag ao lado dele. Usa a versao
commitada (HEAD) de cada repositorio.

Gera, nesta pasta:
- etapa1-pilha/fontes.zip      codigo do backend, do frontend e do RAG (git archive)
- etapa1-pilha/frontend.zip    build do frontend (npm run build)
- etapa2-openrouter/rag/       config.py e provedores.py do RAG
- filemind-aws-recriar.zip     tudo junto, com fim de linha Unix, para subir no CloudShell
"""
import io
import pathlib
import shutil
import subprocess
import sys
import tempfile
import zipfile

AQUI = pathlib.Path(__file__).resolve().parent
REPOS = ('filemind-backend', 'filemind-frontend', 'filemind-rag')


def rodar(comando, pasta):
    print('>', ' '.join(comando), f'(em {pasta.name})')
    return subprocess.run(comando, cwd=pasta, check=True, capture_output=True, shell=sys.platform == 'win32').stdout


def main():
    base = pathlib.Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else AQUI.parent.parent
    faltando = [r for r in REPOS if not (base / r / '.git').exists()]
    if faltando:
        sys.exit(f'Repositorios nao encontrados em {base}: {", ".join(faltando)}')

    with zipfile.ZipFile(AQUI / 'etapa1-pilha' / 'fontes.zip', 'w', zipfile.ZIP_DEFLATED) as fontes:
        for repo in REPOS:
            arquivo = rodar(['git', 'archive', '--format=zip', f'--prefix={repo}/', 'HEAD'], base / repo)
            with zipfile.ZipFile(io.BytesIO(arquivo)) as parte:
                for item in parte.infolist():
                    fontes.writestr(item, parte.read(item))

    front = base / 'filemind-frontend'
    if not (front / 'node_modules').exists():
        rodar(['npm', 'ci'], front)
    with tempfile.TemporaryDirectory() as temporario:
        # Build fora da pasta dist/ do repositorio, para nao alterar arquivos versionados.
        rodar(['npm', 'run', 'build', '--', '--outDir', temporario, '--emptyOutDir'], front)
        build = pathlib.Path(temporario)
        with zipfile.ZipFile(AQUI / 'etapa1-pilha' / 'frontend.zip', 'w', zipfile.ZIP_DEFLATED) as pacote:
            for arquivo in sorted(build.rglob('*')):
                if arquivo.is_file():
                    pacote.write(arquivo, arquivo.relative_to(build).as_posix())

    destino = AQUI / 'etapa2-openrouter' / 'rag' / 'filemind_rag'
    destino.mkdir(parents=True, exist_ok=True)
    for nome in ('config.py', 'provedores.py'):
        shutil.copyfile(base / 'filemind-rag' / 'filemind_rag' / nome, destino / nome)

    saida = AQUI / 'filemind-aws-recriar.zip'
    with zipfile.ZipFile(saida, 'w', zipfile.ZIP_DEFLATED) as final:
        for pasta in ('etapa1-pilha', 'etapa2-openrouter', 'etapa3-acesso-monitor', 'demo'):
            for arquivo in sorted((AQUI / pasta).rglob('*')):
                if not arquivo.is_file():
                    continue
                nome = arquivo.relative_to(AQUI).as_posix()
                dados = arquivo.read_bytes()
                if arquivo.suffix != '.zip':
                    dados = dados.replace(b'\r\n', b'\n')
                info = zipfile.ZipInfo(nome)
                info.external_attr = (0o755 if nome.endswith('.sh') else 0o644) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                final.writestr(info, dados)
        final.write(AQUI / 'README.md', 'README.md')
    print(f'Pronto: {saida}')


if __name__ == '__main__':
    main()
