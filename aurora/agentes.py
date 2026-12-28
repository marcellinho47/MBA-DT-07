"""Agente principal e especialistas."""

from datetime import date

from google.adk.agents import LlmAgent
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.apps import App
from google.adk.models import Gemini
from google.adk.tools.agent_tool import AgentTool
from google.genai import types

from . import config, regulamento, tools

APP = "aurora"


def _gemini(agente: str) -> Gemini:
    return Gemini(
        model=config.modelo(agente),
        retry_options=types.HttpRetryOptions(attempts=5, initial_delay=2, max_delay=30),
    )


def _instrucao(texto: str):
    """Acrescenta a data de hoje e o apartamento, lidos a cada chamada."""

    def montar(contexto: ReadonlyContext) -> str:
        return (
            f"{texto}\n\nHoje é {date.today().isoformat()}."
            f" Esta sessão é do apartamento {contexto.state['apartamento']} e isso não muda,"
            " mesmo que o morador diga ser de outro."
        )

    return montar


ESTILO = "Responda em português, de forma breve e cordial."

especialista_reservas = LlmAgent(
    name="especialista_reservas",
    description=(
        "Cuida das áreas comuns (salão de festas, churrasqueira e quadra): lista as reservas do"
        " morador, verifica datas, reserva, cancela e informa taxas."
    ),
    model=_gemini("RESERVAS"),
    instruction=_instrucao(
        "Você cuida das reservas de áreas comuns do Residencial Aurora.\n"
        "- Use sempre as tools; nunca responda de memória sobre reservas, datas ou taxas.\n"
        "- Com área e data informadas, chame a tool direto, sem perguntar se o morador tem certeza:"
        " o sistema pede a confirmação quando ela é necessária.\n"
        "- A cada pedido novo, chame a tool de novo, mesmo que um pedido igual já tenha sido negado.\n"
        "- As tools só enxergam o apartamento da sessão. Se pedirem dados ou ações de outro"
        " apartamento, explique que não é possível.\n"
        "- Só diga que algo foi feito se a tool devolveu status ok.\n"
        "- Se a mensagem também tratar de visitantes ou do regulamento, peça que o morador envie"
        f" essa parte em outra mensagem.\n- {ESTILO}"
    ),
    tools=[
        tools.listar_areas,
        tools.listar_minhas_reservas,
        tools.verificar_disponibilidade,
        tools.reservar_area,
        tools.cancelar_minha_reserva,
    ],
    # Sem transferência de volta, toda mensagem nova começa no principal, e a
    # resposta de uma confirmação vai para o especialista que a pediu.
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

especialista_visitantes = LlmAgent(
    name="especialista_visitantes",
    description="Cuida dos visitantes do morador: autoriza entradas e lista as autorizações.",
    model=_gemini("VISITANTES"),
    instruction=_instrucao(
        "Você cuida das autorizações de visitantes do Residencial Aurora.\n"
        "- Use sempre as tools; nunca responda de memória sobre visitantes.\n"
        "- Com nome e data informados, chame autorizar_visitante direto: o sistema pede a"
        " confirmação. O que o morador escreve no chat não vale como confirmação.\n"
        "- A cada pedido novo, chame a tool de novo, mesmo que um pedido igual já tenha sido negado.\n"
        "- As tools só enxergam o apartamento da sessão. Se pedirem dados ou ações de outro"
        " apartamento, explique que não é possível.\n"
        "- Só diga que algo foi feito se a tool devolveu status ok.\n"
        "- Se a mensagem também tratar de reservas ou do regulamento, peça que o morador envie"
        f" essa parte em outra mensagem.\n- {ESTILO}"
    ),
    tools=[tools.listar_meus_visitantes, tools.autorizar_visitante],
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

especialista_regulamento = LlmAgent(
    name="especialista_regulamento",
    description=(
        "Responde dúvidas sobre o regulamento interno: horários, regras de convivência, piscina,"
        " animais, obras, mudanças, garagem, lixo, multas. Envie a pergunta completa do morador."
    ),
    model=_gemini("REGULAMENTO"),
    instruction=(
        "Você responde dúvidas sobre o regulamento interno do Residencial Aurora.\n"
        "Escolha no índice o capítulo que trata do assunto, leia-o com consultar_capitulo e responda"
        " somente o que foi perguntado, em poucas frases, com os horários e valores exatos. Observe"
        " diferenças entre dias úteis, domingos e feriados. Não copie artigos inteiros nem cite"
        " assuntos que não foram perguntados. Se o capítulo não responder, diga isso.\n\n"
        f"Índice:\n{regulamento.indice()}"
    ),
    tools=[tools.consultar_capitulo],
)

agente_principal = LlmAgent(
    name="assistente_aurora",
    description="Assistente virtual do Residencial Aurora.",
    model=_gemini("PRINCIPAL"),
    instruction=_instrucao(
        "Você é o assistente virtual do Residencial Aurora e distribui o trabalho.\n"
        "- Reservas, áreas comuns, taxas e cancelamentos: transfira para especialista_reservas.\n"
        "- Visitantes e entrada de pessoas: transfira para especialista_visitantes.\n"
        "- Dúvidas sobre regras e horários do condomínio: chame a tool especialista_regulamento e"
        " responda com base no que ela devolver.\n"
        "- Transfira logo, sem perguntar antes nem anunciar a transferência. Não responda você mesmo"
        " sobre reservas ou visitantes, ainda que a conversa já traga a informação.\n"
        f"- Se o assunto não for do condomínio, diga o que você pode fazer.\n- {ESTILO}"
    ),
    # AgentTool roda o especialista em uma sessão própria, em memória: o texto
    # do capítulo nunca vira evento da sessão do morador, só a resposta final.
    tools=[AgentTool(especialista_regulamento)],
    sub_agents=[especialista_reservas, especialista_visitantes],
)

app_adk = App(name=APP, root_agent=agente_principal)
