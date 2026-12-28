# Assistente virtual do Residencial Aurora

API em Python com Google ADK 2.17.1 em que o morador conversa para reservar áreas comuns, cancelar as próprias reservas, autorizar visitantes e tirar dúvidas do regulamento. O modelo decide o caminho; o código decide o que é permitido.

## Arquitetura

```
HTTP ──> aurora/api.py ──> Runner ──> assistente_aurora (principal)
                                        ├─ transferência ──> especialista_reservas ───┐
                                        ├─ transferência ──> especialista_visitantes ─┤
                                        └─ AgentTool ──────> especialista_regulamento │
                                                               └─ um capítulo por vez │
         var/sessoes.db (conversas)      var/condominio.db (dados) <── aurora/tools.py┘
```

| Agente | Responsabilidade | Como é acionado | Por quê |
|---|---|---|---|
| `assistente_aurora` | Recebe toda mensagem nova e escolhe o especialista. Não tem tools de reservas ou visitantes. | É o agente raiz do `App`. | Um só ponto de entrada, com instruções curtas. |
| `especialista_reservas` | Lista, verifica, reserva e cancela áreas comuns. | Transferência (`sub_agents`). | Precisa rodar na sessão do morador: é nela que o pedido de confirmação fica gravado e é retomado. |
| `especialista_visitantes` | Autoriza e lista visitantes. | Transferência (`sub_agents`). | O mesmo motivo. Fica separado para que cada agente tenha só as tools do seu assunto. |
| `especialista_regulamento` | Escolhe no índice um capítulo, lê e responde. | `AgentTool`. | Roda em uma sessão temporária, em memória. O texto do capítulo é descartado, e só a resposta volta para a conversa. |

**Retomada das confirmações.** Os especialistas de reservas e visitantes usam `disallow_transfer_to_parent` e `disallow_transfer_to_peers`. Assim o Runner tem só dois destinos possíveis: a resposta de uma confirmação vai para o especialista que a pediu, e qualquer outra mensagem começa no principal. A contrapartida é que uma mensagem com dois assuntos é atendida em partes: o especialista pede que o morador envie o restante em outra mensagem.

**Armazenamento.** Dois arquivos SQLite em `var/`, sem serviço externo. `condominio.db` é acessado só por `aurora/banco.py`; `sessoes.db` pertence ao `DatabaseSessionService` do ADK. Os arquivos de `dados/` são apenas lidos.

**Modelos.** O padrão dos quatro agentes é `gemini-3.1-flash-lite`, porque as tarefas são curtas (rotear, chamar uma tool, resumir um capítulo). Cada agente pode usar outro modelo pelo `.env`.

## Garantias

### 1. Cobrança ou acesso só com confirmação

- **Onde:** `_exige_confirmacao` em [`aurora/tools.py`](aurora/tools.py), chamada por `reservar_area` (quando `taxa > 0`) e por `autorizar_visitante` (sempre). `confirmacoes_pendentes` e `responder_confirmacao` em [`aurora/api.py`](aurora/api.py).
- **Como:** sem `tool_context.tool_confirmation`, a tool registra o pedido e retorna antes da gravação. A rota calcula as pendências a partir dos eventos gravados e responde `409` a qualquer `id` que não esteja entre elas.
- **Por que não depende do modelo:** quem decide se há cobrança é a taxa no banco. A aprovação só chega por um `FunctionResponse` que a rota de confirmações monta; a rota de mensagens só cria texto, e as tools não têm parâmetro de confirmação.

### 2. Cada sessão pertence a um apartamento

- **Onde:** `criar_sessao` em [`aurora/api.py`](aurora/api.py) grava o apartamento no state. `_apartamento` em [`aurora/tools.py`](aurora/tools.py) é a única forma de as tools o lerem. Os filtros `WHERE apartamento = ?` estão em `reservas_do`, `cancelar_reserva` e `visitantes_do`, em [`aurora/banco.py`](aurora/banco.py).
- **Como:** o cancelamento é um único `UPDATE` que exige o apartamento da sessão. `data_livre` devolve só verdadeiro ou falso.
- **Por que não depende do modelo:** nenhuma tool tem parâmetro de apartamento, então não há como o modelo pedir dados de outro. Nenhuma tool altera o state.

### 3. Nada se perde no reinício

- **Onde:** `sessoes = DatabaseSessionService(...)` em [`aurora/api.py`](aurora/api.py) e `preparar` em [`aurora/banco.py`](aurora/banco.py).
- **Como:** cada evento e cada mudança são gravados em disco. Ao subir, `preparar` só carrega os dados iniciais se o banco estiver vazio. Pendências também sobrevivem, porque são lidas dos eventos.
- **Por que não depende do modelo:** a persistência é feita pelo Runner e pelas tools em toda execução.

### 4. O regulamento é consultado, não carregado

- **Onde:** `capitulo` e `indice` em [`aurora/regulamento.py`](aurora/regulamento.py), `consultar_capitulo` em [`aurora/tools.py`](aurora/tools.py) e `AgentTool(especialista_regulamento)` em [`aurora/agentes.py`](aurora/agentes.py).
- **Como:** o especialista recebe só os títulos dos capítulos e lê um de cada vez, até o limite de `MAX_CAPITULOS_POR_CONSULTA`. O agente principal não recebe nem o índice.
- **Por que não depende do modelo:** o `AgentTool` executa o especialista em uma sessão separada, então o retorno de `consultar_capitulo` nunca é gravado na sessão do morador. Nenhuma tool devolve o regulamento inteiro, e o limite de capítulos é verificado no código. O modelo ainda redige a resposta final, a partir somente dos capítulos que leu.

### 5. Dois moradores, uma reserva

- **Onde:** índice `uma_reserva_ativa_por_area_e_data` e função `criar_reserva` em [`aurora/banco.py`](aurora/banco.py); `except banco.DataOcupada` em `reservar_area`, em [`aurora/tools.py`](aurora/tools.py).
- **Como:** o índice único parcial `(area, data) WHERE ativa = 1` faz o segundo `INSERT` falhar. A tool transforma essa falha em uma recusa normal, e a API responde `200`.
- **Por que não depende do modelo:** quem recusa é o SQLite, no instante da gravação. A consulta feita antes serve só para não pedir uma confirmação inútil.

Os códigos de reserva são sorteados em `criar_reserva` e são chave primária. Cancelar só marca `ativa = 0`, então um código usado nunca se repete.

## Como rodar

### Pré-requisitos

- [uv](https://docs.astral.sh/uv/getting-started/installation/) (ele instala o Python 3.12 se for preciso)
- Uma chave do [Google AI Studio](https://aistudio.google.com/apikey)

### Variáveis do `.env`

```bash
cp .env.example .env
```

| Variável | Obrigatória | Uso |
|---|---|---|
| `GOOGLE_API_KEY` | sim | Chave do Google AI Studio |
| `MODELO_PRINCIPAL`, `MODELO_RESERVAS`, `MODELO_VISITANTES`, `MODELO_REGULAMENTO` | não | Modelo de cada agente. Vazias, vale `gemini-3.1-flash-lite` |

### Instalar

```bash
uv sync
```

### Restaurar os dados iniciais

```bash
uv run python -m aurora.restaurar
```

Reservas e visitantes voltam ao estado de `dados/`. As conversas são mantidas.

### Subir a API

```bash
uv run python -m aurora.api
```

A API responde em `http://localhost:8000`, com documentação interativa em `/docs`. Para parar, use Ctrl+C; subir de novo com o mesmo comando mantém conversas e dados.
