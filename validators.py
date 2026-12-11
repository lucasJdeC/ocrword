"""Validação de dados críticos (CPF, CNPJ, datas, valores).

Nunca corrige automaticamente: apenas sinaliza para conferência humana.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import List, Tuple

RE_CNPJ = re.compile(r"(?<!\d)\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}(?!\d)")
RE_CPF = re.compile(r"(?<!\d)(?:\d{3}\.\d{3}\.\d{3}-\d{2}|\d{11})(?!\d)")
RE_DATE = re.compile(r"(?<!\d)\d{1,2}/\d{1,2}/\d{2,4}(?!\d)")
RE_TIME = re.compile(r"(?<![\w/])\d{1,2}\s?h\s?[0-9oOlI]{1,2}\s?m?(?!\w)")
RE_MONEY = re.compile(r"R\$\s?\d{1,3}(?:\.\d{3})*(?:,\d{2})?|R\$\s?\d+(?:,\d{2})?")


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def cpf_valido(s: str) -> bool:
    d = _digits(s)
    if len(d) != 11 or d == d[0] * 11:
        return False
    for n in (9, 10):
        soma = sum(int(d[i]) * (n + 1 - i) for i in range(n))
        dv = (soma * 10 % 11) % 10
        if dv != int(d[n]):
            return False
    return True


def cnpj_valido(s: str) -> bool:
    d = _digits(s)
    if len(d) != 14 or d == d[0] * 14:
        return False
    pesos1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    pesos2 = [6] + pesos1
    for pesos, pos in ((pesos1, 12), (pesos2, 13)):
        soma = sum(int(x) * p for x, p in zip(d[:pos], pesos))
        resto = soma % 11
        dv = 0 if resto < 2 else 11 - resto
        if dv != int(d[pos]):
            return False
    return True


def data_valida(s: str) -> bool:
    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            datetime.strptime(s, fmt)
            return True
        except ValueError:
            continue
    return False


def hora_valida(s: str) -> bool:
    m = re.fullmatch(r"(\d{1,2})h(\d{2})m?", re.sub(r"\s", "", s))
    return bool(m) and int(m.group(1)) < 24 and int(m.group(2)) < 60


def verificar(texto: str) -> List[Tuple[str, str, bool]]:
    """Retorna [(tipo, trecho, valido)] para cada dado crítico encontrado."""
    achados: List[Tuple[str, str, bool]] = []
    usado: List[Tuple[int, int]] = []

    def livre(m):
        return not any(m.start() < e and m.end() > s for s, e in usado)

    for m in RE_CNPJ.finditer(texto):
        usado.append((m.start(), m.end()))
        achados.append(("cnpj", m.group(), cnpj_valido(m.group())))
    for m in RE_CPF.finditer(texto):
        if livre(m):
            usado.append((m.start(), m.end()))
            achados.append(("cpf", m.group(), cpf_valido(m.group())))
    for m in RE_DATE.finditer(texto):
        achados.append(("data", m.group(), data_valida(m.group())))
    for m in RE_TIME.finditer(texto):
        achados.append(("hora", m.group(), hora_valida(m.group())))
    for m in RE_MONEY.finditer(texto):
        achados.append(("valor", m.group(), True))
    return achados


def flags_para(texto: str) -> List[str]:
    """Flags do bloco: dados inválidos (exigem atenção) e valores monetários (conferir)."""
    out = []
    for tipo, trecho, ok in verificar(texto):
        if not ok:
            out.append(f"{tipo}_invalido:{trecho}")
        elif tipo == "valor":
            out.append(f"valor:{trecho}")
    return out


def flag_similar_names(doc):
    """Sinaliza variações de nomes em maiúsculas; nunca altera nomes automaticamente."""
    from difflib import SequenceMatcher
    candidates=[]
    for _,block in doc.all_blocks():
        if block.type == 'image':
            continue
        for m in re.finditer(r'\b[A-ZÀ-Ý]{3,}(?:\s+(?:DE|DA|DO|DOS|DAS|[A-ZÀ-Ý]{3,})){2,8}\b',block.text):
            candidates.append((block,m.group()))
    for i,(block,name) in enumerate(candidates):
        for other,reference in candidates[:i]:
            if block is other or name==reference:
                continue
            a,b=name.replace(' ',''),reference.replace(' ','')
            if min(len(a),len(b))>=14 and SequenceMatcher(None,a,b).ratio()>=.88:
                for target,value in ((block,reference),(other,name)):
                    flag='nome_divergente:'+value
                    if flag not in target.flags: target.flags.append(flag)
