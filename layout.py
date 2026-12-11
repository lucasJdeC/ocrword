"""Análise de layout: transforma linhas soltas em blocos estruturados.

Heurísticas simples e previsíveis. Um modelo de layout pode substituir estas
regras depois sem alterar o resto do pipeline.
"""
from __future__ import annotations

import re
import statistics
from collections import Counter
from typing import List, Optional

from .model import Block, Line, PARAGRAPH, TITLE, LIST_ITEM, TABLE
from . import validators

RE_BULLET = re.compile(r"^\s*(?:[•●▪■◦*·]\s*|[-–—]\s+)")
RE_NUMBER = re.compile(r"^\s*(?:(?:\d{1,3}|[a-zA-Z])[\.\)]\s+|\d{1,2}(?:\.\d{1,2})+\.?\s+|§\s?\d+)")
RE_FIELD = re.compile(r"^\s*[A-ZÀ-Ý][A-Za-zÀ-ú\-\.]*(?:\s[A-Za-zÀ-ú\-\.]+){0,2}\s?:")
RE_PAGENUM = re.compile(r"^\s*(?:p[áa]gina|p[áa]g\.?|folha|fl\.?)\s+\d+(?:\s*(?:de|/)\s*\d+)?\s*$", re.I)


# ---------------------------------------------------------------- linhas / colunas
def _segs(l: Line):
    return l.segments if l.segments else [[l.text, ""]]


def _cy(l: Line) -> float:
    return (l.bbox[1] + l.bbox[3]) / 2


def _rows(lines: List[Line]) -> List[List[Line]]:
    """Agrupa em linhas visuais; funde fragmentos vizinhos (típico de OCR)."""
    rows: List[List[Line]] = []
    for ln in sorted(lines, key=_cy):
        if rows:
            ref = rows[-1]
            ry0 = statistics.mean(x.bbox[1] for x in ref)
            ry1 = statistics.mean(x.bbox[3] for x in ref)
            overlap = min(ry1, ln.bbox[3]) - max(ry0, ln.bbox[1])
            if overlap >= 0.55 * min(ry1 - ry0, ln.height):
                ref.append(ln)
                continue
        rows.append([ln])

    out = []
    for row in rows:
        row.sort(key=lambda l: l.bbox[0])
        cur = row[0]
        merged = []
        for nxt in row[1:]:
            gap = nxt.bbox[0] - cur.bbox[2]
            if gap < 1.2 * max(cur.height, nxt.height) and cur.colored == nxt.colored:
                cur = Line(
                    text=f"{cur.text} {nxt.text}",
                    bbox=(cur.bbox[0], min(cur.bbox[1], nxt.bbox[1]),
                          nxt.bbox[2], max(cur.bbox[3], nxt.bbox[3])),
                    size=max(cur.size, nxt.size), bold=cur.bold and nxt.bold,
                    conf=min(cur.conf, nxt.conf), colored=cur.colored, font=cur.font or nxt.font,
                    segments=((_segs(cur) + [[" ", ""]] + _segs(nxt))
                              if (cur.segments or nxt.segments) else None),
                )
            else:
                merged.append(cur)
                cur = nxt
        merged.append(cur)
        out.append(merged)
    return out


def _common_font(lines) -> Optional[str]:
    fonts = [l.font for l in lines if l.font]
    return Counter(fonts).most_common(1)[0][0] if fonts else None


# ---------------------------------------------------------------- tabelas
def _find_tables(rows):
    runs, i, n = [], 0, len(rows)
    while i < n:
        if len(rows[i]) >= 2:
            j = i
            while (j + 1 < n and len(rows[j + 1]) >= 2 and
                   rows[j + 1][0].bbox[1] - max(l.bbox[3] for l in rows[j])
                   < 2.0 * rows[j][0].height):
                j += 1
            if j - i + 1 >= 3:
                runs.append((i, j))
                i = j + 1
                continue
        i += 1
    return runs


def _col_for(frag: Line, cols) -> int:
    best, best_ov = -1, 0.0
    for k, (a, b) in enumerate(cols):
        ov = min(b, frag.bbox[2]) - max(a, frag.bbox[0])
        if ov > best_ov:
            best, best_ov = k, ov
    if best >= 0:
        return best
    cx = (frag.bbox[0] + frag.bbox[2]) / 2
    return min(range(len(cols)), key=lambda k: abs((cols[k][0] + cols[k][1]) / 2 - cx))


RE_NUMERIC = re.compile(r"^[\d\.\,\s%R\$/-]+$")


def _looks_like_header(grid) -> bool:
    """1ª linha sem números e colunas de dados numéricas logo abaixo = cabeçalho (escaneado não informa negrito)."""
    if len(grid) < 3:
        return False
    head, rest = grid[0], grid[1:]
    if any(RE_NUMERIC.match(c) for c in head if c):
        return False
    return any(RE_NUMERIC.match(r[i]) for r in rest for i in range(len(head)) if i < len(r) and r[i])


def _table_block(rows) -> Block:
    ref = max(rows, key=len)
    cols = [(c.bbox[0], c.bbox[2]) for c in ref]
    grid = []
    for row in rows:
        cells = [""] * len(cols)
        for frag in row:
            k = _col_for(frag, cols)
            cells[k] = f"{cells[k]} {frag.text}".strip()
        grid.append(cells)
    flat = [l for r in rows for l in r]
    right = max(l.bbox[2] for l in flat)
    starts = [c[0] for c in cols]
    widths = [starts[i + 1] - starts[i] for i in range(len(starts) - 1)] + [max(right - starts[-1], 20.0)]
    text = "\n".join(" | ".join(r) for r in grid)
    return Block(
        type=TABLE, text=text, rows=grid,
        bbox=(min(l.bbox[0] for l in flat), min(l.bbox[1] for l in flat),
              max(l.bbox[2] for l in flat), max(l.bbox[3] for l in flat)),
        size=round(statistics.mean(l.size for l in flat), 1),
        conf=min(l.conf for l in flat),
        header_bold=all(l.bold for l in rows[0]) or _looks_like_header(grid),
        flags=validators.flags_para(text), col_widths=widths,
        font=_common_font(flat),
    )


# ---------------------------------------------------------------- parágrafos
def _list_kind(text: str) -> Optional[str]:
    if RE_BULLET.match(text):
        return "bullet"
    if RE_NUMBER.match(text):
        return "number"
    return None


def _align(line: Line, page_w: float, left: float, right: float) -> str:
    cx = (line.bbox[0] + line.bbox[2]) / 2
    if abs(cx - page_w / 2) < 0.03 * page_w and line.bbox[0] - left > 0.05 * page_w:
        return "center"
    if line.bbox[2] > right - 0.03 * page_w and line.bbox[0] - left > 0.25 * page_w:
        return "right"
    return "left"


def _upper(text: str) -> bool:
    letters = [c for c in text if c.isalpha() and c not in "ªº"]
    return len(letters) >= 4 and all(c.isupper() for c in letters)


RE_LABEL = re.compile(r"\b(CNPJ|CPF|RG|CEP)(?=\d)")
RE_NUM_ORD = re.compile(r"\b(N[º°])(?=\d)")
RE_MONEY = re.compile(r"\b(?:R\$|Rs|RS|R5)\s?(\d{1,3})\.\s?(\d{3})\s?,\s?(\d{2})")
RE_RS = re.compile(r"\b(?:Rs|RS)\s?(?=\d)")
RE_AREA = re.compile(r"(\d+),\s?(\d{2})\s?m[2²]\b")
RE_AREA2 = re.compile(r"(\d)\s?m2\b")
RE_COLON = re.compile(r"\b(Nome|CPF|RG|CNPJ|E-?mail|Telefone|Celular|Endereço|Data de nascimento|CEP):(?=\S)")
RE_DIGIT_WORD = re.compile(r"^(\d)(?=[A-ZÀ-Ý][a-zà-ú])")
RE_NUM_PREFIX = re.compile(r"^\s*(?:\d{1,3}(?:\.\d{1,2})*\.?|[a-zA-Z][\.\)])\s+")


def _fix_text(text: str) -> str:
    """Erros típicos de OCR em dados de contrato: rótulos colados, R$, m², espaços em valores."""
    text = RE_NUM_ORD.sub(r"\1 ", RE_LABEL.sub(r"\1 ", text))
    text = RE_MONEY.sub(r"R$ \1.\2,\3", text)
    text = RE_RS.sub("R$ ", text)
    text = RE_AREA.sub(r"\1,\2 m²", text)
    text = RE_AREA2.sub(r"\1 m²", text)
    text = RE_COLON.sub(r"\1: ", text)
    return RE_DIGIT_WORD.sub(r"\1 ", text)


def _join_segments(lines: List[Line]):
    if not any(l.segments for l in lines):
        return None
    out = []
    for i, l in enumerate(lines):
        if i:
            out.append([" ", ""])
        out += [list(sg) for sg in _segs(l)]
    return out


def _join(lines: List[Line]) -> str:
    text = lines[0].text.strip()
    for ln in lines[1:]:
        nxt = ln.text.strip()
        if text.endswith("-") and nxt[:1].islower():
            text = text[:-1] + nxt
        else:
            text = f"{text} {nxt}"
    return _fix_text(text)


def _context(lines: List[Line]):
    left = statistics.median(sorted(l.bbox[0] for l in lines)[: max(1, len(lines) // 2)])
    right = max(l.bbox[2] for l in lines)
    median_size = statistics.median(l.size for l in lines)
    # espaçamento "normal" entre linhas do mesmo parágrafo: o que vem depois de linhas cheias
    pitches = [b.bbox[1] - a.bbox[1] for a, b in zip(lines, lines[1:])
               if a.bbox[2] > right - 4 * a.height and b.bbox[1] > a.bbox[1]]
    base = statistics.median(pitches) if pitches else None
    return left, right, median_size, base


def _paragraphs(lines: List[Line], page_w: float, ctx, size_tol: float = 0.15,
                title_ratio: float = 1.25) -> List[Block]:
    if not lines:
        return []
    left, right, median_size, base = ctx

    groups: List[List[Line]] = []
    for ln in lines:
        if not groups:
            groups.append([ln])
            continue
        prev, first = groups[-1][-1], groups[-1][0]
        prev_kind = _list_kind(first.text)
        same_row = (min(prev.bbox[3], ln.bbox[3]) - max(prev.bbox[1], ln.bbox[1])
                    >= 0.55 * min(prev.height, ln.height)
                    and 0 <= ln.bbox[0] - prev.bbox[2] < 3 * prev.height)
        if same_row:
            new_par = False
        elif base:
            new_par = (ln.bbox[1] - prev.bbox[1]) > 1.4 * base
        else:
            new_par = (ln.bbox[1] - prev.bbox[3]) > 0.6 * prev.height
        if not new_par and not same_row:
            if _list_kind(ln.text):
                new_par = True
            elif ln.colored != prev.colored:
                new_par = True
            elif RE_FIELD.match(ln.text) and len(ln.text.split(":")[0]) <= 24:
                new_par = True                      # campo de formulário ("Nome:", "CPF:")
            elif (len(prev.text) <= 28 and len(ln.text) <= 28
                  and not prev.text.rstrip().endswith(",")):
                new_par = True                      # lista de itens curtos, um por linha
            elif (_align(ln, page_w, left, right) == "center"
                  and _align(prev, page_w, left, right) == "center"):
                new_par = True                      # linhas centralizadas são blocos separados
            elif (_upper(ln.text) != _upper(prev.text)
                  and min(len(ln.text.split()), len(prev.text.split())) >= 2
                  and (_upper(ln.text) and len(ln.text.split()) >= 2
                       or _upper(prev.text) and len(prev.text.split()) >= 2)):
                new_par = True                      # título em caixa-alta vs texto normal
            elif abs(ln.size - prev.size) > size_tol * prev.size:
                new_par = True
            elif _align(ln, page_w, left, right) != _align(prev, page_w, left, right):
                new_par = True
            elif (prev_kind is None and ln.bbox[0] - prev.bbox[0] > 1.5 * prev.height
                  and _align(ln, page_w, left, right) == "left"):
                new_par = True                      # recuo de primeira linha
            elif prev.bbox[2] < right - 2.5 * prev.height and prev.text.rstrip()[-1:] in ".:;":
                new_par = True                      # linha curta terminando em pontuação
            elif (prev.bbox[2] < right - 0.12 * page_w and prev.text.rstrip()[-1:] == ","
                  and ln.text.lstrip()[:1].isupper()):
                new_par = True                      # vocativo / fecho ("Prezados senhores,")
        if new_par:
            groups.append([ln])
        else:
            groups[-1].append(ln)

    blocks: List[Block] = []
    for g in groups:
        text = _join(g)
        size = statistics.mean(l.size for l in g)
        bold = all(l.bold for l in g)
        align = _align(g[0], page_w, left, right)
        kind = _list_kind(g[0].text)
        core = RE_NUM_PREFIX.sub("", text)
        if kind == "number" and len(g) == 1 and _upper(core) and len(core.split()) >= 2 and len(core) <= 80:
            btype = TITLE                           # "1. IDENTIFICAÇÃO DAS PARTES"
        elif kind:
            btype = LIST_ITEM
        elif any(l.colored for l in g):
            btype = PARAGRAPH                       # manuscrito/carimbo não é título
        elif len(g) <= 2 and (size >= title_ratio * median_size
                              or (align == "center" and (bold or _upper(text)))):
            btype = TITLE
        elif len(g) == 1 and _upper(text) and len(text.split()) >= 2 and len(text) <= 80:
            btype = TITLE
        else:
            btype = PARAGRAPH
        flags = validators.flags_para(text)
        if any(l.colored for l in g):
            flags.append("texto_colorido")
        blocks.append(Block(
            type=btype, text=text, align=align, size=round(size, 1), bold=bold,
            bbox=(min(l.bbox[0] for l in g), min(l.bbox[1] for l in g),
                  max(l.bbox[2] for l in g), max(l.bbox[3] for l in g)),
            conf=min(l.conf for l in g), list_kind=kind, flags=flags, font=_common_font(g),
            segments=_join_segments(g),
        ))

    # texto "centralizado" colado com vizinho de mesmo início é só coincidência de largura
    tol = max(4.0, 0.5 * median_size)
    for i, b in enumerate(blocks):
        if b.align == "center":
            for j in (i - 1, i + 1):
                if 0 <= j < len(blocks) and abs(blocks[j].bbox[0] - b.bbox[0]) < tol:
                    b.align = "left"
                    break

    # marcadores que o OCR não leu: bloco recuado logo após item de lista
    for i, b in enumerate(blocks):
        prev = blocks[i - 1] if i else None
        if (b.type == PARAGRAPH and b.align == "left" and prev and prev.type == LIST_ITEM
                and prev.text.rstrip()[-1:] in ".:;"            # item terminado: não é continuação
                and b.bbox[0] - left > 1.8 * median_size):
            b.type, b.list_kind = LIST_ITEM, "bullet"
            b.flags.append("marcador_inferido")
    return blocks


# ---------------------------------------------------------------- entrada
def build_blocks(lines: List[Line], page_w: float, page_h: float,
                 notes: Optional[List[str]] = None, scan: bool = False,
                 drop_pagenum: bool = True) -> List[Block]:
    lines = [l for l in lines if l.text.strip()]
    rows = _rows(lines)
    if not rows:
        return []

    kept = []
    for row in rows:                                # rodapé "Página X de Y"
        if drop_pagenum and len(row) == 1 and RE_PAGENUM.match(row[0].text) and \
                (row[0].bbox[1] > 0.85 * page_h or row[0].bbox[3] < 0.06 * page_h):
            if notes is not None:
                zona = "rodapé" if row[0].bbox[1] > 0.85 * page_h else "cabeçalho"
                cx = (row[0].bbox[0] + row[0].bbox[2]) / 2 / page_w
                al = "right" if cx > 0.6 else "left" if cx < 0.4 else "center"
                notes.append(f"Removido {zona}: '{row[0].text.strip()}' @{al}")
            continue
        kept.append(row)
    rows = kept

    tables, in_table = [], set()
    for i, j in _find_tables(rows):
        tables.append(_table_block(rows[i: j + 1]))
        in_table.update(range(i, j + 1))

    all_text = [l for k, row in enumerate(rows) if k not in in_table for l in row]
    segments, cur = [], []
    for k, row in enumerate(rows):                  # tabelas separam os trechos de texto
        if k in in_table:
            if cur:
                segments.append(cur)
            cur = []
        else:
            cur.extend(row)
    if cur:
        segments.append(cur)
    blocks = list(tables)
    if all_text:
        ctx = _context(all_text)
        for seg in segments:
            blocks += _paragraphs(seg, page_w, ctx, 0.35 if scan else 0.15, 1.4 if scan else 1.25)
        if scan:                                   # tamanhos medidos no OCR são ruidosos
            ms = ctx[2]
            body = max(9.0, min(13.0, round(ms * 2) / 2))
            for b in blocks:
                b.size = (min(20.0, max(body, round(body * b.size / ms)))
                          if b.type == TITLE else body)
    blocks.sort(key=lambda b: (b.bbox[1], b.bbox[0]))
    return blocks


def attach_rules(blocks: List[Block], rules) -> None:
    """Marca os blocos que tinham uma linha horizontal logo abaixo (campo de formulário, sublinhado)
    ou logo acima (linha de assinatura). rules: [(x0, y, x1)] em pt, mesma escala dos blocos."""
    tables = [b for b in blocks if b.type == TABLE]
    texts = [b for b in blocks if b.type not in (TABLE, "image") and (b.text or "").strip()]
    for x0, y, x1 in rules:
        if any(t.bbox[0] - 4 <= x1 and x0 <= t.bbox[2] + 4 and t.bbox[1] - 4 <= y <= t.bbox[3] + 4
               for t in tables):
            continue                                # borda de tabela: já vira grade
        best = None
        for b in texts:                             # linha logo ABAIXO do texto
            lh = min(b.bbox[3] - b.bbox[1], max(b.size * 1.4, 8.0))
            if not (b.bbox[3] - 0.35 * lh <= y <= b.bbox[3] + 0.9 * lh):
                continue
            ov = min(x1, b.bbox[2]) - max(x0, b.bbox[0])
            if ov < 0.12 * min(x1 - x0, b.bbox[2] - b.bbox[0]):
                continue
            d = abs(y - b.bbox[3])
            if best is None or d < best[0]:
                best = (d, b)
        if best:
            best[1].rule_below, best[1].rule_span = True, [x0, x1]
            continue
        if any(b.bbox[3] - 0.5 * b.size <= y <= b.bbox[3] + 1.2 * b.size
               and min(x1, b.bbox[2]) - max(x0, b.bbox[0]) > 0 for b in texts):
            continue                                # há texto logo acima da linha: é sublinhado dele, não assinatura
        for b in texts:                             # senão, linha logo ACIMA (assinatura)
            lh = min(b.bbox[3] - b.bbox[1], max(b.size * 1.4, 8.0))
            if not (b.bbox[1] - 1.3 * lh <= y <= b.bbox[1] + 0.2 * lh):
                continue
            bw, rw = b.bbox[2] - b.bbox[0], x1 - x0
            if bw > 0.9 * rw or b.bbox[0] < x0 - 10 or b.bbox[2] > x1 + 10:
                continue                            # assinatura: nome mais estreito que a linha e dentro dela
            d = abs(y - b.bbox[1])
            if best is None or d < best[0]:
                best = (d, b)
        if best and not best[1].rule_above:
            best[1].rule_above, best[1].rule_span = True, [x0, x1]
