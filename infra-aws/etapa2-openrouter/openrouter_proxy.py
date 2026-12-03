import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

import boto3


OPENROUTER_API = "https://openrouter.ai/api/v1"
ROTAS = {
    "/v1/embeddings": ("baai/bge-m3", "deepinfra/fp32", "input"),
    "/v1/chat/completions": (
        "openai/gpt-4.1-mini",
        "azure",
        "messages",
    ),
}
LIMITE_CORPO = 1_048_576


class SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class CatalogoZdr:
    def __init__(self, cliente):
        self.cliente = cliente
        self.trava = Lock()
        self.expira_em = 0.0
        self.rotas = set()

    def aceita(self, modelo, endpoint):
        with self.trava:
            agora = monotonic()
            if agora >= self.expira_em:
                with self.cliente.open(f"{OPENROUTER_API}/endpoints/zdr", timeout=8) as resposta:
                    catalogo = json.load(resposta)
                self.rotas = {
                    (rota.get("model_id"), rota.get("tag"))
                    for rota in catalogo["data"]
                    if rota.get("safety_retention") is False
                }
                self.expira_em = agora + 60
            return (modelo, endpoint) in self.rotas


def servico():
    try:
        chave = boto3.client("ssm").get_parameter(
            Name=os.environ["FILEMIND_OPENROUTER_PARAMETER"],
            WithDecryption=True,
        )["Parameter"]["Value"]
        if not chave.startswith("sk-or-"):
            raise ValueError("Formato inesperado")
    except Exception:
        logging.error("O parâmetro protegido da demo está indisponível ou inválido")
        raise SystemExit(1) from None

    cliente = build_opener(SemRedirecionamento())
    catalogo = CatalogoZdr(cliente)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            if self.path == "/saude":
                self.responder(200, b'{"status":"ok"}')
                return
            self.erro(404, "Rota indisponível")

        def do_POST(self):
            if self.path not in ROTAS:
                self.erro(404, "Rota indisponível")
                return
            modelo, endpoint, campo = ROTAS[self.path]
            try:
                tamanho = int(self.headers.get("Content-Length", "0"))
                if not 0 < tamanho <= LIMITE_CORPO:
                    raise ValueError("Tamanho inválido")
                recebido = json.loads(self.rfile.read(tamanho))
                if not isinstance(recebido, dict) or recebido.get("model") != modelo:
                    raise ValueError("Modelo inválido")
                conteudo = recebido.get(campo)
                if not isinstance(conteudo, list) or not conteudo:
                    raise ValueError("Conteúdo inválido")
            except (UnicodeDecodeError, ValueError):
                self.erro(400, "Requisição inválida para a demo")
                return

            try:
                if not catalogo.aceita(modelo, endpoint):
                    self.erro(503, "A rota ZDR estrita está indisponível")
                    return
            except (URLError, TimeoutError, KeyError, TypeError, ValueError):
                self.erro(503, "A política de retenção da rota está indisponível")
                return

            payload = {
                "model": modelo,
                campo: conteudo,
                "provider": {
                    "only": [endpoint],
                    "allow_fallbacks": False,
                    "data_collection": "deny",
                    "zdr": True,
                },
            }
            if campo == "messages":
                payload["max_tokens"] = 500
                payload["temperature"] = 0

            chamada = Request(
                OPENROUTER_API + self.path.removeprefix("/v1"),
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Authorization": f"Bearer {chave}", "Content-Type": "application/json"},
                method="POST",
            )
            try:
                with cliente.open(chamada, timeout=70) as resposta:
                    corpo = resposta.read()
            except HTTPError as erro:
                logging.warning("OpenRouter recusou %s com HTTP %s", campo, erro.code)
                self.erro(erro.code, "A OpenRouter recusou a chamada da demo")
                return
            except (URLError, TimeoutError):
                logging.warning("OpenRouter indisponível na operação %s", campo)
                self.erro(502, "OpenRouter indisponível")
                return
            self.responder(200, corpo)

        def erro(self, status, mensagem):
            corpo = json.dumps({"mensagem": mensagem}, ensure_ascii=False).encode("utf-8")
            self.responder(status, corpo)

        def responder(self, status, corpo):
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

    endereco = os.environ["FILEMIND_OPENROUTER_BIND"]
    with ThreadingHTTPServer((endereco, 8082), Handler) as servidor:
        servidor.serve_forever()


if __name__ == "__main__":
    servico()
