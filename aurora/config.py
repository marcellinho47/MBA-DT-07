"""Caminhos e variáveis de ambiente."""

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

DADOS = RAIZ / "dados"
VAR = Path(os.getenv("AURORA_VAR") or RAIZ / "var")
BANCO_CONDOMINIO = VAR / "condominio.db"
BANCO_SESSOES = VAR / "sessoes.db"

MODELO_PADRAO = "gemini-3.1-flash-lite"


def modelo(agente: str) -> str:
    return os.getenv(f"MODELO_{agente}") or MODELO_PADRAO
