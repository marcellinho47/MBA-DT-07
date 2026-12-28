"""Dados do condomínio em SQLite. Toda leitura e gravação passa por aqui."""

import json
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from . import config

ESQUEMA = """
CREATE TABLE IF NOT EXISTS apartamentos (
    numero  TEXT PRIMARY KEY,
    morador TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS areas (
    id   TEXT PRIMARY KEY,
    nome TEXT NOT NULL,
    taxa REAL NOT NULL
);
-- Cancelar só muda "ativa" para 0: a linha fica, e a chave primária impede
-- que o código de uma reserva cancelada seja usado de novo.
CREATE TABLE IF NOT EXISTS reservas (
    codigo      TEXT PRIMARY KEY,
    apartamento TEXT NOT NULL REFERENCES apartamentos (numero),
    area        TEXT NOT NULL REFERENCES areas (id),
    data        TEXT NOT NULL,
    ativa       INTEGER NOT NULL DEFAULT 1
);
-- Garantia 5: o próprio INSERT falha se já houver reserva ativa na área e data.
CREATE UNIQUE INDEX IF NOT EXISTS uma_reserva_ativa_por_area_e_data
    ON reservas (area, data) WHERE ativa = 1;
CREATE TABLE IF NOT EXISTS visitantes (
    apartamento TEXT NOT NULL REFERENCES apartamentos (numero),
    nome        TEXT NOT NULL,
    data        TEXT NOT NULL,
    PRIMARY KEY (apartamento, nome, data)
);
"""


class DataOcupada(Exception):
    """Já existe reserva ativa para a área na data."""


@contextmanager
def _conexao() -> Iterator[sqlite3.Connection]:
    """Abre uma transação: confirma no fim, desfaz se houver exceção."""
    config.VAR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.BANCO_CONDOMINIO, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys = ON")
        with con:
            yield con
    finally:
        con.close()


def _ler_json(nome: str) -> list[dict]:
    return json.loads((config.DADOS / nome).read_text(encoding="utf-8"))


def _carregar(con: sqlite3.Connection) -> None:
    con.executemany(
        "INSERT INTO apartamentos VALUES (:numero, :morador)", _ler_json("apartamentos.json")
    )
    con.executemany("INSERT INTO areas VALUES (:id, :nome, :taxa)", _ler_json("areas.json"))
    con.executemany(
        "INSERT INTO reservas (codigo, apartamento, area, data)"
        " VALUES (:codigo, :apartamento, :area, :data)",
        _ler_json("reservas.json"),
    )
    con.executemany(
        "INSERT INTO visitantes VALUES (:apartamento, :nome, :data)", _ler_json("visitantes.json")
    )


def preparar() -> None:
    """Cria as tabelas e carrega os dados iniciais só se o banco for novo."""
    with _conexao() as con:
        con.executescript(ESQUEMA)
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM apartamentos").fetchone() is None:
            _carregar(con)


def restaurar() -> None:
    """Volta o condomínio ao estado dos arquivos de dados/."""
    with _conexao() as con:
        con.executescript(ESQUEMA)
        con.execute("BEGIN IMMEDIATE")
        for tabela in ("visitantes", "reservas", "areas", "apartamentos"):
            con.execute(f"DELETE FROM {tabela}")
        _carregar(con)


def apartamento_existe(numero: str) -> bool:
    with _conexao() as con:
        return con.execute("SELECT 1 FROM apartamentos WHERE numero = ?", (numero,)).fetchone() is not None


def listar_areas() -> list[dict]:
    with _conexao() as con:
        return [dict(linha) for linha in con.execute("SELECT id, nome, taxa FROM areas ORDER BY id")]


def reservas_do(apartamento: str) -> list[dict]:
    with _conexao() as con:
        linhas = con.execute(
            "SELECT codigo, area, data FROM reservas"
            " WHERE apartamento = ? AND ativa = 1 ORDER BY data, area",
            (apartamento,),
        )
        return [dict(linha) for linha in linhas]


def data_livre(area: str, data: str) -> bool:
    """Diz só se a data está livre, nunca de quem é a reserva."""
    with _conexao() as con:
        linha = con.execute(
            "SELECT 1 FROM reservas WHERE area = ? AND data = ? AND ativa = 1", (area, data)
        ).fetchone()
        return linha is None


def criar_reserva(apartamento: str, area: str, data: str) -> str:
    """Grava a reserva e devolve o código. Levanta DataOcupada se perder a disputa."""
    while True:
        codigo = f"RSV-{secrets.token_hex(4).upper()}"
        try:
            with _conexao() as con:
                con.execute(
                    "INSERT INTO reservas (codigo, apartamento, area, data) VALUES (?, ?, ?, ?)",
                    (codigo, apartamento, area, data),
                )
            return codigo
        except sqlite3.IntegrityError as erro:
            if erro.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                raise DataOcupada from erro
            if erro.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY:
                raise
            # Código repetido: sorteia outro.


def cancelar_reserva(apartamento: str, area: str, data: str) -> str | None:
    """Cancela a reserva se ela for do apartamento. Devolve o código ou None."""
    with _conexao() as con:
        linha = con.execute(
            "UPDATE reservas SET ativa = 0"
            " WHERE apartamento = ? AND area = ? AND data = ? AND ativa = 1 RETURNING codigo",
            (apartamento, area, data),
        ).fetchone()
        return linha["codigo"] if linha else None


def visitantes_do(apartamento: str) -> list[dict]:
    with _conexao() as con:
        linhas = con.execute(
            "SELECT nome, data FROM visitantes WHERE apartamento = ? ORDER BY data, nome",
            (apartamento,),
        )
        return [dict(linha) for linha in linhas]


def autorizar_visitante(apartamento: str, nome: str, data: str) -> None:
    with _conexao() as con:
        con.execute("INSERT OR IGNORE INTO visitantes VALUES (?, ?, ?)", (apartamento, nome, data))
