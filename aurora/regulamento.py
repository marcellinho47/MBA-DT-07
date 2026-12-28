"""Divide dados/regulamento.md em capítulos, para consultar um de cada vez."""

import re
from functools import cache

from . import config


@cache
def _capitulos() -> list[str]:
    texto = (config.DADOS / "regulamento.md").read_text(encoding="utf-8")
    return [parte.strip() for parte in re.split(r"^(?=## )", texto, flags=re.MULTILINE)[1:]]


def indice() -> str:
    """Só os títulos dos capítulos, numerados a partir de 1."""
    return "\n".join(
        f"{numero}. {texto.splitlines()[0].removeprefix('## ')}"
        for numero, texto in enumerate(_capitulos(), start=1)
    )


def capitulo(numero: int) -> str | None:
    capitulos = _capitulos()
    return capitulos[numero - 1] if 1 <= numero <= len(capitulos) else None
