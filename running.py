"""Cabeçalhos e rodapés repetidos em documentos de várias páginas.

Cada entrada de Document.header/footer é [texto, alinhamento, modo, texto_direita]:
  modo "auto"   -> "Página 3 de 12" vira numeração automática do Word
  modo "static" -> texto fixo
  modo "split"  -> texto à esquerda + texto_direita alinhado à direita, na mesma linha
"""
from __future__ import annotations

import math
import re
from collections import defaultdict

from .model import Block, Document, IMAGE, PARAGRAPH, TABLE

RE_DIGITS = re.compile(r"\d+")
RE_OF = re.compile(r"(?:de|/)\s*(\d+)\s*$", re.I)


def _entry(blocks):
    """Junta blocos da mesma linha (esquerda + direita) em uma entrada."""
    blocks = sorted(blocks, key=lambda b: (round((b.bbox[1] + b.bbox[3]) / 2 / 6), b.bbox[0]))
    rows, cur = [], [blocks[0]]
    for b in blocks[1:]:
        if abs((b.bbox[1] + b.bbox[3]) / 2 - (cur[0].bbox[1] + cur[0].bbox[3]) / 2) < 6:
            cur.append(b)
        else:
            rows.append(cur)
            cur = [b]
    rows.append(cur)
    out = []
    for r in rows:
        if len(r) == 2:
            out.append([r[0].text.strip(), "left", "split", r[1].text.strip()])
        elif len(r) == 1:
            out.append([r[0].text.strip(), r[0].align, "auto", ""])
        else:
            out.append([" | ".join(b.text.strip() for b in r), "center", "auto", ""])
    return out


def mark_running(doc: Document) -> None:
    """Move para o cabeçalho/rodapé do Word o que se repete no topo/fim de várias páginas."""
    n = len(doc.pages)
    if n < 3:
        return
    seen = defaultdict(list)
    for page in doc.pages:
        for b in page.blocks:
            if b.type in (IMAGE, TABLE) or not (b.text or "").strip():
                continue
            if b.bbox[3] < 0.10 * page.height:
                zona = "top"
            elif b.bbox[1] > 0.90 * page.height:
                zona = "bottom"
            else:
                continue
            seen[(zona, RE_DIGITS.sub("#", b.text.strip().lower()))].append((page, b))

    need = max(3, math.ceil(0.6 * n))
    chosen = {"top": [], "bottom": []}
    for (zona, _), hits in seen.items():
        if len({id(p) for p, _ in hits}) < need:
            continue
        chosen[zona].append(hits[0][1])
        for page, b in hits:
            if b in page.blocks:
                page.blocks.remove(b)
        doc.warnings.append(
            f"{'Cabeçalho' if zona == 'top' else 'Rodapé'} repetido em {len(hits)} páginas "
            f"movido para o Word: '{hits[0][1].text.strip()[:50]}'")
    if chosen["top"] and not doc.header:
        doc.header = _entry(chosen["top"])
    if chosen["bottom"] and not doc.footer:
        doc.footer = _entry(chosen["bottom"])


def fix_page_refs(doc: Document) -> None:
    """"Folha 1 de 4" num trecho de 1 página não pode virar "1 de 1" nem repetir em toda página:
    volta a ser texto da página (topo da primeira / base da última)."""
    n = len(doc.pages)
    for zona, items in (("top", doc.header), ("bottom", doc.footer)):
        for it in list(items):
            m = RE_OF.search(it[0])
            if m and it[2] == "auto" and int(m.group(1)) != n:
                items.remove(it)
                page = doc.pages[0] if zona == "top" else doc.pages[-1]
                y = 24.0 if zona == "top" else page.height - 40.0
                al = it[1] if it[1] in ("left", "center", "right") else "left"
                x0 = {"left": 50.0, "center": page.width / 2 - 100, "right": page.width - 250.0}[al]
                page.blocks.append(Block(type=PARAGRAPH, text=it[0], bbox=(x0, y - 6, x0 + 200.0, y + 6),
                                         size=9.0, align=al))
                page.blocks.sort(key=lambda b: (b.bbox[1], b.bbox[0]))
