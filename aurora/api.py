"""API do assistente. Subir com: uv run python -m aurora.api"""

import asyncio
import logging
from collections import defaultdict
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, HTTPException
from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions import DatabaseSessionService, Session
from google.genai import types
from pydantic import BaseModel, StrictBool

from . import banco, config
from .agentes import APP, app_adk

log = logging.getLogger("aurora")

USUARIO = "morador"  # O morador é identificado pelo apartamento no state da sessão.
PEDIDO_CONFIRMACAO = "adk_request_confirmation"

config.VAR.mkdir(parents=True, exist_ok=True)
sessoes = DatabaseSessionService(f"sqlite+aiosqlite:///{config.BANCO_SESSOES.as_posix()}")
runner = Runner(app=app_adk, session_service=sessoes)
# Uma execução por vez em cada sessão. Sessões diferentes correm em paralelo.
travas: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


@asynccontextmanager
async def ciclo_de_vida(_: FastAPI):
    banco.preparar()
    yield
    await runner.close()


api = FastAPI(title="Residencial Aurora", lifespan=ciclo_de_vida)


class NovaSessao(BaseModel):
    apartamento: str


class Mensagem(BaseModel):
    texto: str


class RespostaConfirmacao(BaseModel):
    id: str
    confirmado: StrictBool


async def obter_sessao(session_id: str) -> Session:
    sessao = await sessoes.get_session(app_name=APP, user_id=USUARIO, session_id=session_id)
    if sessao is None:
        raise HTTPException(404, "Sessão não encontrada.")
    return sessao


def confirmacoes_pendentes(eventos: list[Event]) -> list[dict]:
    """Pedidos de confirmação gravados na sessão que ainda não foram respondidos."""
    pendentes: dict[str, dict] = {}
    for evento in eventos:
        for chamada in evento.get_function_calls():
            if chamada.name == PEDIDO_CONFIRMACAO:
                pedido = chamada.args["toolConfirmation"]["payload"]
                pendentes[chamada.id] = {"id": chamada.id, **pedido}
        if evento.author == "user":
            for resposta in evento.get_function_responses():
                pendentes.pop(resposta.id, None)
    return list(pendentes.values())


async def executar(session_id: str, conteudo: types.Content) -> dict:
    """Roda o agente e monta a resposta das rotas de conversa."""
    textos: list[str] = []
    resultado_tool = ""  # Mensagem da última ação concluída nesta execução.
    falha: str | None = None
    try:
        async for evento in runner.run_async(
            user_id=USUARIO, session_id=session_id, new_message=conteudo
        ):
            if evento.error_code:
                falha = f"{evento.error_code}: {evento.error_message}"
            for retorno in evento.get_function_responses():
                dados = retorno.response or {}
                if dados.get("status") in ("ok", "ocupada", "negada") and "mensagem" in dados:
                    resultado_tool = dados["mensagem"]
            if evento.is_final_response() and evento.content:
                textos += [p.text for p in evento.content.parts or [] if p.text and not p.thought]
    except Exception as erro:
        log.exception("Falha na execução do agente")
        falha = str(erro)

    pendentes = confirmacoes_pendentes((await obter_sessao(session_id)).events)
    # Se o modelo falhou depois de a ação terminar, informa o resultado real dela.
    resposta = "\n".join(textos).strip() or resultado_tool
    if falha and not resposta:
        log.error("Sem resposta do modelo: %s", falha)
        raise HTTPException(503, "O assistente está indisponível no momento. Tente de novo.")
    return {"resposta": resposta, "confirmacoes_pendentes": pendentes}


@api.post("/sessoes", status_code=201)
async def criar_sessao(corpo: NovaSessao) -> dict:
    if not banco.apartamento_existe(corpo.apartamento):
        raise HTTPException(404, "Apartamento não encontrado.")
    # Garantia 2: único ponto em que o apartamento da sessão é definido.
    sessao = await sessoes.create_session(
        app_name=APP, user_id=USUARIO, state={"apartamento": corpo.apartamento}
    )
    return {"session_id": sessao.id}


@api.post("/sessoes/{session_id}/mensagens")
async def enviar_mensagem(session_id: str, corpo: Mensagem) -> dict:
    await obter_sessao(session_id)
    async with travas[session_id]:
        return await executar(
            session_id, types.Content(role="user", parts=[types.Part(text=corpo.texto)])
        )


@api.post("/sessoes/{session_id}/confirmacoes")
async def responder_confirmacao(session_id: str, corpo: RespostaConfirmacao) -> dict:
    await obter_sessao(session_id)
    async with travas[session_id]:
        # Relê dentro da trava: outra resposta pode ter acabado de consumir o id.
        sessao = await obter_sessao(session_id)
        if corpo.id not in {p["id"] for p in confirmacoes_pendentes(sessao.events)}:
            raise HTTPException(409, "Não existe confirmação pendente com esse id nesta sessão.")
        resposta = types.FunctionResponse(
            id=corpo.id, name=PEDIDO_CONFIRMACAO, response={"confirmed": corpo.confirmado}
        )
        return await executar(
            session_id, types.Content(role="user", parts=[types.Part(function_response=resposta)])
        )


@api.get("/sessoes/{session_id}/eventos")
async def listar_eventos(session_id: str) -> list[dict]:
    sessao = await obter_sessao(session_id)
    return [evento.model_dump(mode="json", exclude_none=True) for evento in sessao.events]


@api.get("/apartamentos/{numero}/reservas")
async def listar_reservas(numero: str) -> list[dict]:
    return banco.reservas_do(numero)


@api.get("/apartamentos/{numero}/visitantes")
async def listar_visitantes(numero: str) -> list[dict]:
    return banco.visitantes_do(numero)


if __name__ == "__main__":
    uvicorn.run(api, host="127.0.0.1", port=8000)
