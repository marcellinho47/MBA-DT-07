"""Tools dos especialistas. As regras do condomínio valem aqui, não no prompt.

Nenhuma tool tem parâmetro de apartamento: ele vem sempre do state da sessão,
gravado pela API na criação e nunca alterado depois.
"""

import re
import unicodedata
from datetime import date

from google.adk.tools import ToolContext

from . import banco, regulamento

MAX_CAPITULOS_POR_CONSULTA = 2


def _apartamento(tool_context: ToolContext) -> str:
    return tool_context.state["apartamento"]


def _erro(mensagem: str) -> dict:
    return {"status": "erro", "mensagem": mensagem}


def _slug(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", sem_acento.lower()).strip("-")


def _achar_area(texto: str) -> dict | None:
    procurado = _slug(texto)
    for area in banco.listar_areas():
        if procurado in (area["id"], _slug(area["nome"])):
            return area
    return None


def _data_iso(texto: str) -> str | None:
    try:
        return date.fromisoformat(texto.strip()).isoformat()
    except ValueError:
        return None


def _validar(area: str, data: str) -> tuple[dict | None, str | None, dict | None]:
    """Devolve (área, data, erro)."""
    achada = _achar_area(area)
    if achada is None:
        ids = ", ".join(a["id"] for a in banco.listar_areas())
        return None, None, _erro(f"Área desconhecida. Áreas disponíveis: {ids}.")
    dia = _data_iso(data)
    if dia is None:
        return None, None, _erro("Data inválida. Use o formato AAAA-MM-DD.")
    return achada, dia, None


def _exige_confirmacao(tool_context: ToolContext, acao: str, hint: str, detalhes: dict) -> dict | None:
    """Garantia 1: só devolve None (pode executar) com a aprovação do sistema.

    `tool_confirmation` é preenchido pelo ADK a partir da resposta que a rota de
    confirmações envia. Nem o texto do morador nem os argumentos do modelo o alteram.
    """
    confirmacao = tool_context.tool_confirmation
    if confirmacao is None:
        tool_context.request_confirmation(hint=hint, payload={"acao": acao, "detalhes": detalhes})
        tool_context.actions.skip_summarization = True
        return {"status": "aguardando_confirmacao", "mensagem": "Nada foi executado ainda."}
    if not confirmacao.confirmed:
        return {"status": "negada", "mensagem": "O morador negou a confirmação. Nada foi alterado."}
    return None


# --- Reservas ---------------------------------------------------------------


def listar_areas() -> dict:
    """Lista as áreas comuns com id, nome e taxa em reais (0 = sem cobrança)."""
    return {"status": "ok", "areas": banco.listar_areas()}


def listar_minhas_reservas(tool_context: ToolContext) -> dict:
    """Lista as reservas ativas do apartamento desta sessão."""
    return {"status": "ok", "reservas": banco.reservas_do(_apartamento(tool_context))}


def verificar_disponibilidade(area: str, data: str) -> dict:
    """Informa se uma área comum está livre em uma data.

    Args:
        area: id da área, por exemplo "salao-de-festas", "churrasqueira" ou "quadra".
        data: data no formato AAAA-MM-DD.
    """
    achada, dia, erro = _validar(area, data)
    if erro:
        return erro
    livre = banco.data_livre(achada["id"], dia)
    return {"status": "ok", "area": achada["id"], "data": dia, "situacao": "livre" if livre else "ocupada"}


def reservar_area(area: str, data: str, tool_context: ToolContext) -> dict:
    """Reserva uma área comum para o apartamento desta sessão.

    Se a área tiver taxa, o sistema pede a confirmação do morador por conta própria.

    Args:
        area: id da área, por exemplo "salao-de-festas", "churrasqueira" ou "quadra".
        data: data no formato AAAA-MM-DD.
    """
    achada, dia, erro = _validar(area, data)
    if erro:
        return erro
    ocupada = {
        "status": "ocupada",
        "mensagem": f"{achada['nome']}: a data {dia} já está ocupada. A reserva não foi feita.",
    }
    # Evita pedir confirmação à toa. Quem garante a exclusividade é o INSERT.
    if tool_context.tool_confirmation is None and not banco.data_livre(achada["id"], dia):
        return ocupada
    if achada["taxa"] > 0:
        pendencia = _exige_confirmacao(
            tool_context,
            acao="reservar_area",
            hint=f"Reservar {achada['nome']} em {dia}, com taxa de R$ {achada['taxa']:.2f}.",
            detalhes={"area": achada["id"], "data": dia, "taxa": achada["taxa"]},
        )
        if pendencia:
            return pendencia
    try:
        codigo = banco.criar_reserva(_apartamento(tool_context), achada["id"], dia)
    except banco.DataOcupada:
        return ocupada
    return {
        "status": "ok",
        "mensagem": f"Reserva feita: {achada['nome']} em {dia}. Código {codigo}.",
        "codigo": codigo,
    }


def cancelar_minha_reserva(area: str, data: str, tool_context: ToolContext) -> dict:
    """Cancela uma reserva do apartamento desta sessão. Não pede confirmação.

    Args:
        area: id da área, por exemplo "salao-de-festas", "churrasqueira" ou "quadra".
        data: data da reserva no formato AAAA-MM-DD.
    """
    achada, dia, erro = _validar(area, data)
    if erro:
        return erro
    codigo = banco.cancelar_reserva(_apartamento(tool_context), achada["id"], dia)
    if codigo is None:
        return _erro(f"Seu apartamento não tem reserva de {achada['nome']} em {dia}.")
    return {"status": "ok", "mensagem": f"Reserva {codigo} cancelada."}


# --- Visitantes -------------------------------------------------------------


def listar_meus_visitantes(tool_context: ToolContext) -> dict:
    """Lista os visitantes autorizados pelo apartamento desta sessão."""
    return {"status": "ok", "visitantes": banco.visitantes_do(_apartamento(tool_context))}


def autorizar_visitante(nome: str, data: str, tool_context: ToolContext) -> dict:
    """Autoriza a entrada de um visitante para o apartamento desta sessão.

    O sistema sempre pede a confirmação do morador por conta própria.

    Args:
        nome: nome do visitante, como o morador escreveu.
        data: data da visita no formato AAAA-MM-DD.
    """
    nome = " ".join(nome.split())
    if not nome:
        return _erro("Informe o nome do visitante.")
    dia = _data_iso(data)
    if dia is None:
        return _erro("Data inválida. Use o formato AAAA-MM-DD.")
    pendencia = _exige_confirmacao(
        tool_context,
        acao="autorizar_visitante",
        hint=f"Liberar a entrada de {nome} em {dia}.",
        detalhes={"nome": nome, "data": dia},
    )
    if pendencia:
        return pendencia
    banco.autorizar_visitante(_apartamento(tool_context), nome, dia)
    return {"status": "ok", "mensagem": f"Entrada de {nome} autorizada para {dia}."}


# --- Regulamento ------------------------------------------------------------


def consultar_capitulo(numero: int, tool_context: ToolContext) -> dict:
    """Lê um capítulo do regulamento interno.

    Args:
        numero: número do capítulo no índice, em algarismos arábicos.
    """
    chamadas = [
        chamada.id
        for evento in tool_context.session.events
        for chamada in evento.get_function_calls()
        if chamada.name == "consultar_capitulo"
    ]
    if tool_context.function_call_id not in chamadas[:MAX_CAPITULOS_POR_CONSULTA]:
        return _erro("Limite de capítulos por consulta atingido. Responda com o que já leu.")
    texto = regulamento.capitulo(numero)
    if texto is None:
        return _erro("Capítulo inexistente. Use um número do índice.")
    return {"status": "ok", "texto": texto}
