"""Edição rápida: troca de campos no modelo intermediário, com pré-visualização."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List

from .model import Document
from . import validators


@dataclass
class Change:
    page: int
    old: str
    new: str
    context: str


def find(doc: Document, term: str) -> List[Change]:
    """Localiza ocorrências sem alterar nada (pré-visualização)."""
    out = []
    for page, b in doc.all_blocks():
        i = b.text.find(term) if term else -1
        while i != -1:
            ctx = b.text[max(0, i - 25): i + len(term) + 25]
            out.append(Change(page.number, term, term, ctx))
            i = b.text.find(term, i + len(term))
    return out


def apply_replacements(doc: Document, mapping: Dict[str, str]) -> List[Change]:
    """Substitui e reavalia os dados críticos dos blocos alterados."""
    changes: List[Change] = []
    for page, b in doc.all_blocks():
        for old, new in mapping.items():
            if not old or old not in b.text:
                continue
            n = b.text.count(old)
            i = b.text.find(old)
            ctx = b.text[max(0, i - 25): i + len(old) + 25]
            b.text = b.text.replace(old, new)
            if b.rows:
                b.rows = [[c.replace(old, new) for c in r] for r in b.rows]
            changes.extend(Change(page.number, old, new, ctx) for _ in range(n))
            b.flags = validators.flags_para(b.text)
            b.reviewed = False
            b.segments = None
    return changes
