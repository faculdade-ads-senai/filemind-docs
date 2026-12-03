import json
import logging
import os
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


def iniciar_servidor():
    funcao = os.environ["FILEMIND_LAMBDA_PERGUNTAR"]
    cliente = boto3.client(
        "lambda",
        config=Config(read_timeout=125, retries={"total_max_attempts": 1}),
    )

    class PerguntasHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path != "/perguntar":
                self.responder_erro(HTTPStatus.NOT_FOUND, "Rota não encontrada")
                return

            try:
                tamanho = int(self.headers.get("Content-Length", "0"))
                if tamanho < 1:
                    raise ValueError("Corpo ausente")
            except ValueError:
                self.responder_erro(HTTPStatus.BAD_REQUEST, "Corpo da pergunta inválido")
                return

            if tamanho > 65_536:
                self.responder_erro(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Pergunta muito longa")
                return

            try:
                corpo = self.rfile.read(tamanho).decode("utf-8")
            except UnicodeDecodeError:
                self.responder_erro(HTTPStatus.BAD_REQUEST, "Corpo da pergunta inválido")
                return

            try:
                invocacao = cliente.invoke(
                    FunctionName=funcao,
                    InvocationType="RequestResponse",
                    Payload=json.dumps({"body": corpo, "isBase64Encoded": False}).encode(),
                )
                with closing(invocacao["Payload"]) as resposta:
                    if "FunctionError" in invocacao:
                        raise ValueError("A função retornou um erro de execução")
                    resultado = json.load(resposta)
                status = HTTPStatus(resultado["statusCode"])
                conteudo = resultado["body"].encode("utf-8")
            except (BotoCoreError, ClientError, AttributeError, KeyError, TypeError, ValueError):
                logging.exception("Falha na consulta ao RAG em Lambda")
                self.responder_erro(HTTPStatus.BAD_GATEWAY, "Consulta indisponível")
                return

            self.responder(status, conteudo)

        def responder_erro(self, status, mensagem):
            corpo = json.dumps({"mensagem": mensagem}, ensure_ascii=False).encode("utf-8")
            self.responder(status, corpo)

        def responder(self, status, conteudo):
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(conteudo)))
            self.end_headers()
            self.wfile.write(conteudo)

    with ThreadingHTTPServer(("127.0.0.1", 8001), PerguntasHandler) as servidor:
        servidor.serve_forever()


if __name__ == "__main__":
    iniciar_servidor()
