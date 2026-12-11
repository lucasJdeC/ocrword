"""Importação: PDFs (digitais ou escaneados) e imagens -> Document."""
from __future__ import annotations

import math
import os
import re
import statistics
from typing import Callable, List, Optional

import numpy as np
import pymupdf

from .layout import attach_rules, build_blocks
from .running import fix_page_refs, mark_running
from . import validators
from .model import Block, Document, Line, Page, IMAGE, TABLE

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
MIN_DIGITAL_CHARS = 20
OCR_DPI = 200
PREVIEW_DPI = 200
MIN_SKEW, MAX_SKEW = 0.7, 30.0     # graus
A4_W, A4_H = 595.28, 841.89
BLUE_DELTA = 9.0
LOW_CONF = 0.80                     # saturação média da "tinta" acima disso = colorido


class Poly(np.ndarray):
    """Polígono da linha de texto; .words guarda as palavras (texto, confiança, caixa) quando o OCR as fornece."""
    words = None
    base_words = None


class ConversionCancelled(Exception):
    """Interrupção cooperativa; nunca interrompe uma chamada nativa à força."""


class OcrEngine:
    """Envolve o RapidOCR (ONNX, local). Carregamento sob demanda."""

    def __init__(self, precise: bool = True, check_cancel=None):
        self.check_cancel = check_cancel or (lambda: None)
        self._engine = None
        self.precise = precise      # True: vota entre 3 escalas (mais lento, mais exato)

    def _get(self):
        if self._engine is None:
            try:
                from rapidocr import RapidOCR                 # versões novas
            except ImportError:
                from rapidocr_onnxruntime import RapidOCR     # versões antigas
            self._engine = RapidOCR()
        return self._engine

    def read(self, image):
        """Aceita caminho ou array. Retorna lista de (polígono_px, texto, confiança)."""
        self.check_cancel()
        eng = self._get()
        self.check_cancel()
        try:
            res = eng(image, return_word_box=True)
        except TypeError:
            res = eng(image)
        self.check_cancel()
        items = []
        if hasattr(res, "txts"):
            if res.txts is None:
                return []
            wr = getattr(res, "word_results", None)
            for i, (box, txt, sc) in enumerate(zip(res.boxes, res.txts, res.scores)):
                poly = np.asarray(box, dtype=float).view(Poly)
                if wr and i < len(wr) and wr[i]:
                    poly.words = [(w[0], float(w[1]), np.asarray(w[2], dtype=float)) for w in wr[i]]
                items.append((poly, txt, float(sc)))
        else:
            lst = res[0] if isinstance(res, tuple) else res
            for box, txt, sc in (lst or []):
                items.append((np.asarray(box, dtype=float).view(Poly), txt, float(sc)))
        return items


# ------------------------------------------------------------------ OCR de página
def _skew_angle(items) -> float:
    """Inclinação do texto (graus) estimada pelas próprias caixas do OCR."""
    angs = []
    for poly, txt, _ in items:
        dx = float(poly[1][0] - poly[0][0])
        dy = float(poly[1][1] - poly[0][1])
        h = abs(float(poly[3][1] - poly[0][1]))
        if len(txt) >= 6 and dx > 2.5 * max(h, 1.0):
            angs.append(math.degrees(math.atan2(dy, dx)))
    return statistics.median(angs) if len(angs) >= 2 else 0.0


def _ink_color(arr, bbox):
    """(azul-menos-vermelho, croma, (r,g,b)) dos pixels mais escuros da caixa = cor da tinta."""
    x0, y0, x1, y1 = [int(v) for v in bbox]
    h, w = arr.shape[:2]
    crop = arr[max(0, y0):min(h, y1), max(0, x0):min(w, x1)].reshape(-1, 3).astype(int)
    if len(crop) < 20:
        return None
    ink = crop[np.argsort(crop.mean(axis=1))[:max(8, len(crop) // 12)]]
    rgb = tuple(int(v) for v in ink.mean(axis=0))
    return float((ink[:, 2] - ink[:, 0]).mean()), float((ink.max(axis=1) - ink.min(axis=1)).mean()), rgb


def color_base(vals) -> float:
    """Linha de base: o preto do texto impresso desta página (cada foto tem seu tom)."""
    blue = [v[0] for v in vals if v]
    return float(np.percentile(blue, 20)) if blue else 0.0


def is_colored(v, base: float) -> bool:
    return bool(v) and (v[0] - base > BLUE_DELTA or abs(v[0] - base) > 40 or v[1] > 45)


def color_hex(v) -> str:
    """Cor para o Word: tom da tinta, com mais saturação (foto desbota a caneta) e mais escuro."""
    r, g, b = v[2]
    lum = (r + g + b) / 3.0
    r, g, b = [max(0, min(255, int((lum + (c - lum) * 2.6) * 0.80))) for c in (r, g, b)]
    return f"#{r:02X}{g:02X}{b:02X}"


def color_flags(arr, boxes):
    vals = [_ink_color(arr, b) for b in boxes]
    base = color_base(vals)
    return [is_colored(v, base) for v in vals]


def line_segments(arr, poly, txt, line_val, base):
    """([[texto, cor]], colorido?) — separa o que é impresso do que é caneta, palavra a palavra."""
    line_col = is_colored(line_val, base)
    words = getattr(poly, "words", None)
    if not words:
        return ([[txt, color_hex(line_val)]] if line_col else None), line_col
    pieces, prev = [], ""
    for w, _, box in words:
        v = _ink_color(arr, _bounds(box))
        if v is None:
            hx = prev
        else:
            hx = color_hex(v) if is_colored(v, base) else ""
        prev = hx
        pieces.append([w, hx])
    if not any(hx for _, hx in pieces):
        return ([[txt, color_hex(line_val)]] if line_col else None), line_col
    segs = []
    for i, (w, hx) in enumerate(pieces):
        if segs and segs[-1][1] == hx:
            segs[-1][0] += " " + w
        else:
            if segs:
                segs[-1][0] += " "
            segs.append([w, hx])
    colored_chars = sum(len(t) for t, c in segs if c)
    return segs, colored_chars >= 0.5 * max(sum(len(t) for t, _ in segs), 1)


def _normalize(arr):
    """Remove sombra/gradiente de fundo (foto de celular) -> cinza com fundo branco."""
    import cv2
    import numpy as np
    g = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    f = min(1.0, 800.0 / max(g.shape))
    small = cv2.resize(g, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f < 1 else g
    bg = cv2.medianBlur(cv2.dilate(small, np.ones((7, 7), np.uint8)), 41)
    if f < 1:
        bg = cv2.resize(bg, (g.shape[1], g.shape[0]), interpolation=cv2.INTER_LINEAR)
    return cv2.divide(g, np.maximum(bg, 1), scale=255)


def _read_scaled(engine: OcrEngine, norm, scale: float):
    """OCR da imagem normalizada em outra escala; devolve itens nas coordenadas da escala 1.0."""
    import cv2
    import numpy as np
    if scale != 1.0:
        interp = cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA
        norm = cv2.resize(norm, None, fx=scale, fy=scale, interpolation=interp)
    rgb = cv2.cvtColor(norm, cv2.COLOR_GRAY2RGB)
    out = []
    for poly, txt, sc in engine.read(rgb):
        q = (np.asarray(poly, dtype=float) / scale).view(Poly)
        if getattr(poly, "words", None):
            q.words = [(t, c, np.asarray(bx, dtype=float) / scale) for t, c, bx in poly.words]
        out.append((q, txt, sc))
    return out


def _bounds(poly):
    return (float(poly[:, 0].min()), float(poly[:, 1].min()),
            float(poly[:, 0].max()), float(poly[:, 1].max()))


def _iou(a, b) -> float:
    iw = min(a[2], b[2]) - max(a[0], b[0])
    ih = min(a[3], b[3]) - max(a[1], b[1])
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = iw * ih
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


_ORD = "ºª°"


def _core(t: str) -> str:
    return "".join(c for c in t if not c.isspace() and c not in _ORD)


def _vote(candidates):
    """Combina leituras de várias escalas, linha a linha.

    Maioria pelo "esqueleto" do texto (sem espaços/ordinais); dentro do vencedor,
    prefere a versão que manteve º/ª e a que tem mais espaços (o erro típico é perdê-los).
    """
    base = candidates[0]
    others = [[(_bounds(p), t, s) for p, t, s in c] for c in candidates[1:]]
    result = []
    for poly, txt, sc in base:
        bb = _bounds(poly)
        pool = [(txt, sc)]
        for lst in others:
            best = max(lst, key=lambda it: _iou(bb, it[0]), default=None)
            if best is not None and _iou(bb, best[0]) >= 0.5:
                pool.append((best[1], best[2]))
        groups = {}
        for t, c in pool:
            groups.setdefault(_core(t), []).append((t, c))
        key = max(groups, key=lambda k: (len(groups[k]), len(k)))
        chosen = max(groups[key], key=lambda tc: (sum(ch in _ORD for ch in tc[0]),
                                                  tc[0].count(" "), tc[1]))
        base_words = getattr(poly, "words", None)
        if base_words and _core(chosen[0]) != _core(txt):
            poly = np.array(poly).view(Poly)               # texto veio de outra escala: sem palavras
            poly.base_words = base_words
        elif base_words:
            poly.base_words = base_words
        result.append((poly, chosen[0], chosen[1]))
    return result


def _clean_crop(crop, printed_boxes):
    """Recorte de assinatura/carimbo/anotação com fundo transparente. Nunca descarta tinta:

    - fundo sólido colorido (logotipo, selo): recorte opaco, como está;
    - demais: toda a tinta fica (inclusive rótulos que o OCR não leu); só dentro das linhas impressas
      que continuam como texto editável fica apenas a tinta colorida (caneta que cruza o nome),
      para não duplicar o texto.
    Devolve (imagem, modo).
    """
    import cv2
    from PIL import Image
    a = np.asarray(crop.convert("RGB"))
    bg = cv2.medianBlur(cv2.dilate(a, np.ones((9, 9), np.uint8)), 21)
    nrm = cv2.divide(a, np.maximum(bg, 1), scale=255)
    dark = 255 - nrm.min(axis=2).astype(int)
    chroma = nrm.max(axis=2).astype(int) - nrm.min(axis=2).astype(int)
    if (chroma > 35).mean() >= 0.30:
        return crop, "opaco"
    alpha = np.clip((dark - 20) * 4, 0, 255).astype(np.uint8)
    # Cor da foto original: a divisão por um fundo quase preto pode produzir
    # croma artificial em bordas de letras impressas.
    rgb = a.astype(np.int16)
    colored_ink = (((rgb[...,2]-rgb[...,0] > 20) & (rgb[...,2]-rgb[...,1] > 10)) |
                   ((rgb[...,0]-rgb[...,2] > 60) & (rgb[...,0]-rgb[...,1] > 40)))
    pen = np.where(colored_ink, alpha, 0).astype(np.uint8)
    # A remoção de um nome impresso não deve apagar a linha sob a assinatura.
    rule = cv2.morphologyEx((dark > 35).astype(np.uint8), cv2.MORPH_OPEN,
                            np.ones((1,max(20,int(a.shape[1]*.15))),np.uint8))
    rule_alpha = np.where(rule,alpha,0).astype(np.uint8)
    for x0, y0, x1, y1 in printed_boxes:
        ys, xs = slice(max(0, int(y0)), max(0, int(y1))), slice(max(0, int(x0)), max(0, int(x1)))
        alpha[ys, xs] = np.maximum(pen[ys, xs],rule_alpha[ys, xs])
    return Image.fromarray(np.dstack([nrm, alpha]), "RGBA"), "misto"


def _merge_close(boxes, tol: float):
    """Funde caixas que se tocam (ou ficam a menos de `tol` uma da outra)."""
    boxes = [list(b) for b in boxes]
    changed = True
    while changed:
        changed, out = False, []
        for b in boxes:
            for m in out:
                if b[0] <= m[2] + tol and m[0] <= b[2] + tol and b[1] <= m[3] + tol and m[1] <= b[3] + tol:
                    m[:] = [min(b[0], m[0]), min(b[1], m[1]), max(b[2], m[2]), max(b[3], m[3])]
                    changed = True
                    break
            else:
                out.append(b)
        boxes = out
    return [tuple(b) for b in boxes]


RE_SIGN_LABEL = re.compile(r"^(vendedor[a]?|comprador[a]?|esposa|esposo|c[ôo]njuge|testemunhas?|locador[a]?|"
                           r"locat[áa]ri[oa]|fiador[a]?|contratante|contratad[oa]|promitente|outorgante|"
                           r"outorgad[oa]|cedente|cession[áa]ri[oa]|assinatura|ciente)\s*:?$", re.I)
RE_SEAL = re.compile(r"(^\d{4}\.[A-Z]{2}\d{6}-\d)|(selo|autenticidade|f[eé] p[úu]blica|tabeli[ãa]o|consulte)", re.I)
MARK_FILLED = 0.12          # densidade de tinta: acima = caixa marcada (☑), abaixo = vazia (☐)


def scan_page(engine: OcrEngine, path: str, assets: str, tag: str, px_to_pt: float,
              notes: List[str]):
    """OCR com normalização de fundo, correção de inclinação, votação entre escalas,
    cor da tinta por palavra, linhas horizontais e detecção de logotipos/carimbos/assinaturas.

    Retorna (linhas, blocos_de_imagem, imagem_final, (larg_px, alt_px), linhas_horizontais_pt).
    """
    from PIL import Image
    from . import graphics

    img = Image.open(path).convert("RGB")
    arr = np.asarray(img)
    norm = _normalize(arr)

    probe = _read_scaled(engine, norm, 0.7)
    def orientation_score(readings):
        return sum(len(t)*s*s for poly,t,s in readings
                   if (_bounds(poly)[2]-_bounds(poly)[0]) > 1.5*(_bounds(poly)[3]-_bounds(poly)[1]))
    score = orientation_score(probe)
    total = sum(len(t)*s*s for _,t,s in probe)
    if score < .65*max(total,1):
        best=(score,0,probe)
        for turn in (90,180,270):
            candidate=_read_scaled(engine,np.rot90(norm,turn//90).copy(),.7)
            candidate_score=orientation_score(candidate)
            if candidate_score > best[0]*1.15+5:
                best=(candidate_score,turn,candidate)
        if best[1]:
            img=img.rotate(best[1],expand=True)
            path=os.path.join(assets,f"{tag}_orientada.png")
            img.save(path)
            arr=np.asarray(img)
            norm=_normalize(arr)
            probe=best[2]
            notes.append(f"{tag}: orientação corrigida em {best[1]} graus.")
    angle = _skew_angle(probe)
    reuse = probe
    if MIN_SKEW <= abs(angle) <= MAX_SKEW:
        border = np.concatenate([arr[:6].reshape(-1, 3), arr[-6:].reshape(-1, 3),
                                 arr[:, :6].reshape(-1, 3), arr[:, -6:].reshape(-1, 3)])
        fill = tuple(int(v) for v in np.median(border, axis=0))
        size0 = img.size
        img = img.rotate(angle, expand=True, resample=Image.BICUBIC, fillcolor=fill)
        img = img.resize(size0, Image.LANCZOS)          # mantém o tamanho da página (e o A4 do Word)
        path = os.path.join(assets, f"{tag}_endireitada.png")
        img.save(path)
        arr = np.asarray(img)
        norm = _normalize(arr)
        reuse = None
        notes.append(f"{tag}: inclinação de {abs(angle):.1f}° corrigida.")

    cands = [_read_scaled(engine, norm, 1.0)]
    if engine.precise:
        cands.append(reuse if reuse is not None else _read_scaled(engine, norm, 0.7))
        same = sum(1 for poly, txt, _ in cands[0]
                   if any(txt == t2 and _iou(_bounds(poly), _bounds(p2)) >= 0.5
                          for p2, t2, _ in cands[1]))
        if same < 0.97 * max(len(cands[0]), 1):          # leituras divergem: vale a terceira escala
            cands.append(_read_scaled(engine, norm, 1.5))
    items = _vote(cands)

    boxes = [_bounds(poly) for poly, _, _ in items]
    H = img.height
    vals = [_ink_color(arr, bx) for bx in boxes]
    base = color_base(vals)
    colored = [is_colored(v, base) for v in vals]

    black_signature_regs = []
    signature_regs = _merge_close(graphics.signature_regions(arr, boxes, [t for _,t,_ in items], [sc for _,_,sc in items], black_signature_regs), 0)

    # "Vendedor: <rabisco>" é UMA linha para o OCR: o rótulo continua texto, só o rabisco vira imagem
    hand_regions, items2 = [], []
    for poly, txt, sc in items:
        ws = getattr(poly, "base_words", None) or getattr(poly, "words", None)
        sign_line = bool(ws) and len(ws) > 1 and bool(RE_SIGN_LABEL.match(ws[0][0].strip()))
        if not ws or (sc >= 0.90 and not sign_line):
            items2.append((poly, txt, sc))
            continue
        hand, rest = [], []
        for wi, w in enumerate(ws):
            wv = _ink_color(arr, _bounds(w[2]))
            blue = bool(wv) and is_colored(wv, base) and wv[0] - base > BLUE_DELTA
            is_hand = blue and (w[1] < 0.90 or (sign_line and wi > 0))      # linha de assinatura: o resto é rabisco
            (hand if is_hand else rest).append(w)
        if not hand or len(hand) == len(ws) or not rest or any(w[1] < 0.90 for w in rest):
            items2.append((poly, txt, sc))               # rótulo ilegível: a linha INTEIRA vira imagem,
            continue                                     # assim nenhum rótulo some do documento
        hb = [_bounds(w[2]) for w in hand]
        hand_regions.append((min(b[0] for b in hb) - 6, min(b[1] for b in hb) - 6,
                             max(b[2] for b in hb) + 6, max(b[3] for b in hb) + 6))
        rb = [_bounds(w[2]) for w in rest]
        x0, y0, x1, y1 = min(b[0] for b in rb), min(b[1] for b in rb), max(b[2] for b in rb), max(b[3] for b in rb)
        np_ = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=float).view(Poly)
        np_.words = [(w[0], w[1], np.asarray(w[2], dtype=float)) for w in rest]
        items2.append((np_, " ".join(w[0] for w in rest), float(np.mean([w[1] for w in rest]))))
    if hand_regions:
        items = items2
        boxes = [_bounds(poly) for poly, _, _ in items]
        vals = [_ink_color(arr, bx) for bx in boxes]
        colored = [is_colored(v, base) for v in vals]
    med_h = statistics.median([b[3] - b[1] for b in boxes]) if boxes else 20.0

    tilt = [abs(math.degrees(math.atan2(float(p[1][1] - p[0][1]), float(p[1][0] - p[0][0])))) > 6
            for p, _, _ in items]

    # regiões gráficas (logo, carimbo, assinatura) + texto de marca colado a elas
    regions, absorbed_idx = list(signature_regs), set()
    for gx0, gy0, gx1, gy1 in graphics.detect(arr, boxes):
        gh, grown, absorbed = gy1 - gy0, [gx0, gy0, gx1, gy1], 0
        rv = _ink_color(arr, (gx0, gy0, gx1, gy1))
        handwriting = bool(rv) and rv[0] - base > BLUE_DELTA          # caneta azul: rótulos ficam como texto
        if gh <= 0.12 * H and not handwriting:
            for ib, (bx0, by0, bx1, by1) in enumerate(boxes):
                if tilt[ib]:
                    continue                           # bilhete inclinado não gruda no carimbo
                overlap_y = min(gy1, by1) - max(gy0, by0)
                gap = max(bx0 - gx1, gx0 - bx1, 0)
                if absorbed < 3 and overlap_y >= 0.5 * (by1 - by0) and gap <= 0.6 * gh:
                    grown = [min(grown[0], bx0), min(grown[1], by0), max(grown[2], bx1), max(grown[3], by1)]
                    absorbed += 1
                    absorbed_idx.add(ib)
        regions.append(tuple(grown))

    regions += _merge_close(hand_regions, 1.2 * med_h)      # pedaços da mesma assinatura viram uma imagem
    tilted_boxes = []
    if sum(colored) <= 0.5 * max(len(boxes), 1):
        # tinta colorida lida com pouca confiança = assinatura/rabisco/selo, não texto
        for bx, (poly, txt, sc), col in zip(boxes, items, colored):
            if col and sc < 0.90:
                regions.append((bx[0] - 6, bx[1] - 6, bx[2] + 6, bx[3] + 6))
        # bilhete à mão inclinado em relação à página (anotação na margem): vira imagem
        tilted = []
        for bx, (poly, txt, sc), col in zip(boxes, items, colored):
            ang = math.degrees(math.atan2(float(poly[1][1] - poly[0][1]), float(poly[1][0] - poly[0][0])))
            if col and abs(ang) > 6:
                tilted.append((bx[0] - 6, bx[1] - 6, bx[2] + 6, bx[3] + 6))
        tilted_boxes = _merge_close(tilted, 0.8 * med_h)
        regions += tilted_boxes

    # etiqueta/selo: várias linhas de texto bem menor que o corpo, empilhadas numa área pequena
    tiny = [boxes[i] for i in range(len(boxes)) if (boxes[i][3] - boxes[i][1]) <= 0.85 * med_h
            and not tilt[i]]
    for cl in _merge_close(tiny, 1.2 * med_h):
        n_in = sum(1 for b in tiny if cl[0] <= (b[0] + b[2]) / 2 <= cl[2] and cl[1] <= (b[1] + b[3]) / 2 <= cl[3])
        if n_in >= 4 and (cl[2] - cl[0]) <= 0.45 * img.width and (cl[3] - cl[1]) <= 0.25 * H:
            regions.append((cl[0] - 8, cl[1] - 8, cl[2] + 8, cl[3] + 8))
    seal_regs = []
    seal_idx = [i for i, (_, t, _) in enumerate(items)
                if RE_SEAL.search(t) and ((boxes[i][3] - boxes[i][1]) <= 0.9 * med_h
                                          or re.match(r"^\d{4}\.[A-Z]{2}\d{6}-\d", t))]
    for cl in _merge_close([boxes[i] for i in seal_idx], 1.2 * med_h):   # selo de cartório: imagem, não dado
        if (cl[2] - cl[0]) <= 0.6 * img.width and (cl[3] - cl[1]) <= 0.3 * H:
            seal_regs.append((cl[0] - 8, cl[1] - 8, cl[2] + 8, cl[3] + 8))
            regions.append((cl[0] - 8, cl[1] - 8, cl[2] + 8, cl[3] + 8))
            absorbed_idx.update(i for i in seal_idx
                                if cl[0] - 8 <= (boxes[i][0] + boxes[i][2]) / 2 <= cl[2] + 8
                                and cl[1] - 8 <= (boxes[i][1] + boxes[i][3]) / 2 <= cl[3] + 8)
    junk = {i for i, (bx, (poly, txt, sc)) in enumerate(zip(boxes, items))
            if sc < 0.70 and any(r[0] <= bx[2] and bx[0] <= r[2] and r[1] <= bx[3] and bx[1] <= r[3]
                                 for r in regions)}      # leitura ruim encostada numa região gráfica

    # Fechamento transitivo: A toca B e B toca C => uma imagem, sem duplicação.
    regions = _merge_close(graphics.expand_ink_regions(arr, regions), 0)
    # Recortes opacos absorvem linhas impressas inteiras, nunca meia legenda.
    complete=[]
    for region in regions:
        grown=list(region)
        opaque=any(min(grown[2],r[2])>max(grown[0],r[0]) and
                   min(grown[3],r[3])>max(grown[1],r[1]) for r in seal_regs+black_signature_regs)
        if opaque:
            for _ in range(len(boxes)+1):
                old=tuple(grown)
                for i,b in enumerate(boxes):
                    overlap_x=min(grown[2],b[2])-max(grown[0],b[0])
                    overlap_y=min(grown[3],b[3])-max(grown[1],b[1])
                    if b[3]-b[1]<=2*med_h and overlap_x>.3*(b[2]-b[0]) and overlap_y>.2*(b[3]-b[1]):
                        grown=[min(grown[0],b[0]),min(grown[1],b[1]),max(grown[2],b[2]),max(grown[3],b[3])]
                        absorbed_idx.add(i)
                if tuple(grown)==old: break
        complete.append(tuple(grown))
    regions=_merge_close(complete,0)


    def region_of(b):
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        for ri, r in enumerate(regions):
            if r[0] <= cx <= r[2] and r[1] <= cy <= r[3]:
                return ri
        return -1

    def _is_printed(i: int) -> bool:           # linha impressa, confiante: continua como texto editável
        return not colored[i] and items[i][2] >= 0.9 and not tilt[i]

    image_blocks, modes = [], []
    for k, (x0, y0, x1, y1) in enumerate(regions):
        pad = 4
        cx0, cy0 = max(0, int(x0) - pad), max(0, int(y0) - pad)
        cx1, cy1 = min(img.width, int(x1) + pad), min(img.height, int(y1) + pad)
        text_pad = max(2, .3*med_h)
        printed = [(b[0] - cx0-text_pad, b[1] - cy0-text_pad,
                    b[2] - cx0+text_pad, b[3] - cy0+text_pad)
                   for i, b in enumerate(boxes) if _is_printed(i) and i not in absorbed_idx
                   and b[0] < cx1 and b[2] > cx0 and b[1] < cy1 and b[3] > cy0]
        seal_overlap = any(min(x1,r[2]) > max(x0,r[0]) and min(y1,r[3]) > max(y0,r[1]) for r in seal_regs)
        black_overlap = any(min(x1,r[2]) > max(x0,r[0]) and min(y1,r[3]) > max(y0,r[1]) for r in black_signature_regs)
        if seal_overlap or black_overlap:
            crop, mode = img.crop((cx0,cy0,cx1,cy1)), "opaco"
        else:
            crop, mode = _clean_crop(img.crop((cx0, cy0, cx1, cy1)), printed)
        modes.append(mode)
        ipath = os.path.join(assets, f"{tag}_img{k}.png")
        crop.save(ipath)
        iv = _ink_color(arr, (x0, y0, x1, y1))
        if any(r[0] <= (x0 + x1) / 2 <= r[2] and r[1] <= (y0 + y1) / 2 <= r[3] for r in seal_regs) or \
                any(x0 <= (r[0] + r[2]) / 2 <= x1 and y0 <= (r[1] + r[3]) / 2 <= y1 for r in seal_regs):
            kind = "carimbo_ou_selo"
        elif any(abs(x0 - t[0]) < 1 and abs(y0 - t[1]) < 1 for t in tilted_boxes):
            kind = "anotacao_manuscrita"
        elif any(x0 <= (r[0]+r[2])/2 <= x1 and y0 <= (r[1]+r[3])/2 <= y1 for r in signature_regs):
            kind = "assinatura_provavel"
        elif iv and iv[0] - base > BLUE_DELTA:
            kind = "assinatura_provavel"
        elif iv and (iv[1] > 45 or abs(iv[0] - base) > BLUE_DELTA):
            kind = "carimbo_ou_selo"
        else:
            kind = "imagem"
        image_blocks.append(Block(type=IMAGE, text="", image_path=ipath, flags=[kind],
                                  bbox=tuple(v * px_to_pt for v in (cx0, cy0, cx1, cy1))))

    def hidden(i: int) -> bool:
        """A linha some do texto só se o recorte a mostra. Texto impresso confiante nunca é apagado."""
        if i in absorbed_idx:
            return True
        ri = region_of(boxes[i])
        return ri >= 0 and (modes[ri] == "opaco" or not _is_printed(i))

    keep = [k for k in range(len(boxes)) if k not in junk and not hidden(k)]
    kept_boxes = [boxes[k] for k in keep]

    marks = {}                                     # ☑/☐ que o OCR não leu, à esquerda de itens de lista
    cand = []
    for k in keep:
        words = getattr(items[k][0], "words", None)
        if not words:
            continue
        wx = _bounds(words[0][2])[0]
        if 0.7 * med_h <= wx - boxes[k][0] <= 2.2 * med_h:
            x0, y0, y1 = int(boxes[k][0]), int(boxes[k][1]), int(boxes[k][3])
            crop = norm[max(0, y0):y1, max(0, x0):int(wx) - 2]
            dens = float((crop < 215).mean()) if crop.size else 0.0
            cand.append((k, (x0, y0, wx - 2, y1), dens, boxes[k][0]))
    for c in cand:                                 # só colunas alinhadas (>=3 linhas), senão é acaso
        if sum(1 for o in cand if abs(o[3] - c[3]) <= 0.5 * med_h) >= 3:
            v = _ink_color(arr, c[1])
            marks[c[0]] = ("☑" if c[2] >= MARK_FILLED else "☐",
                           color_hex(v) if is_colored(v, base) else "")

    lines = []
    for k in keep:
        poly, txt, sc = items[k]
        segs, col = line_segments(arr, poly, txt, vals[k], base)
        if k in marks:
            sym, hx = marks[k]
            segs = [[sym + " ", hx]] + (segs or [[txt, ""]])
            txt = re.sub(r"^(\d)(?=[A-ZÀ-Ý][a-zà-ú])", r"\1 ", txt)
            txt = f"{sym} {txt}"
            if not any(c for _, c in segs):
                segs = None
        bbox = tuple(v * px_to_pt for v in boxes[k])
        lines.append(Line(text=txt, bbox=bbox, size=round((bbox[3] - bbox[1]) * 0.68, 1),
                          conf=sc, colored=col, segments=segs))

    rules = [(x0 * px_to_pt, y * px_to_pt, x1 * px_to_pt)
             for x0, y, x1 in graphics.find_rules(arr, kept_boxes)]
    return lines, image_blocks, path, img.size, rules


RE_REMOVED = re.compile(r"^Removido (rodapé|cabeçalho): '(.*)'(?: @(left|center|right))?$")


def absorb_notes(doc: Document, notes: List[str], label: str) -> None:
    """Separa avisos de verdade dos cabeçalhos/rodapés removidos do corpo."""
    for n in notes:
        m = RE_REMOVED.match(n)
        if m:
            target = doc.footer if m.group(1) == "rodapé" else doc.header
            if not target:
                target.append([m.group(2), m.group(3) or "left", "auto", ""])
        else:
            doc.warnings.append(f"{label}{n}" if not n.startswith(("p", "imagem")) else n)


def quality_note(lines, notes: List[str]) -> None:
    """Leitura fraca em geral (manuscrito, foto ruim, baixa resolução) merece aviso claro."""
    if len(lines) < 3:
        return
    confs = [l.conf for l in lines]
    low = sum(c < LOW_CONF for c in confs) / len(confs)
    if statistics.mean(confs) < 0.85 or low > 0.35:
        notes.append("qualidade baixa de leitura (manuscrito, foto ruim ou baixa resolução?): "
                     "confira o texto inteiro.")


RE_LONG_UPPER = re.compile(r"[A-ZÀ-Ý]{15,}")


def flag_suspicious(blocks) -> None:
    """Só em páginas escaneadas: palavra gigante em caixa alta costuma ser espaço perdido."""
    for b in blocks:
        for m in RE_LONG_UPPER.finditer(b.text or ""):
            b.flags.append(f"palavra_colada_suspeita:{m.group()}")


# ------------------------------------------------------------------ PDF digital
def _digital_lines(page: "pymupdf.Page") -> List[Line]:
    lines = []
    for blk in page.get_text("dict")["blocks"]:
        if blk.get("type") != 0:
            continue
        for ln in blk["lines"]:
            spans = [s for s in ln["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = "".join(s["text"] for s in ln["spans"]).strip()
            size = max(s["size"] for s in spans)
            bold = all((s["flags"] & 16) or "bold" in s["font"].lower() for s in spans)
            lines.append(Line(text=text, bbox=tuple(ln["bbox"]), size=round(size, 1),
                              bold=bool(bold), font=spans[0]["font"]))
    return lines


def _digital_images(page: "pymupdf.Page", assets: str, n: int) -> List[Block]:
    blocks = []
    pw, ph = page.rect.width, page.rect.height
    for k, info in enumerate(page.get_image_info()):
        x0, y0, x1, y1 = info["bbox"]
        if (x1 - x0) * (y1 - y0) > 0.8 * pw * ph:
            continue
        path = os.path.join(assets, f"p{n}_img{k}.png")
        page.get_pixmap(clip=pymupdf.Rect(x0, y0, x1, y1), dpi=150).save(path)
        blocks.append(Block(type=IMAGE, text="", bbox=(x0, y0, x1, y1), image_path=path))
    return blocks


def _digital_tables(page, lines):
    """Tabelas com linhas no PDF digital (PyMuPDF). Devolve (blocos_tabela, linhas_restantes)."""
    from collections import Counter
    out = []
    try:
        tabs = page.find_tables().tables
    except Exception:
        return out, lines
    for t in tabs:
        try:
            raw = t.extract()
        except Exception:
            continue
        grid = [[(c or "").replace("\n", " ").strip() for c in r] for r in raw]
        grid = [r for r in grid if any(r)]
        if len(grid) < 2 or max(len(r) for r in grid) < 2:
            continue
        ncols = max(len(r) for r in grid)
        grid = [r + [""] * (ncols - len(r)) for r in grid]
        x0, y0, x1, y1 = t.bbox
        inside = [l for l in lines if x0 - 2 <= (l.bbox[0] + l.bbox[2]) / 2 <= x1 + 2
                  and y0 - 2 <= (l.bbox[1] + l.bbox[3]) / 2 <= y1 + 2]
        if not inside:
            continue
        ids = {id(l) for l in inside}
        lines = [l for l in lines if id(l) not in ids]
        try:        # texto da célula a partir das linhas reais (extract() perde espaços)
            alt = []
            for row in t.rows:
                cells = []
                for c in row.cells:
                    cl = [] if c is None else [
                        l for l in inside if c[0] - 1 <= (l.bbox[0] + l.bbox[2]) / 2 <= c[2] + 1
                        and c[1] - 1 <= (l.bbox[1] + l.bbox[3]) / 2 <= c[3] + 1]
                    cl.sort(key=lambda l: (round(l.bbox[1]), l.bbox[0]))
                    cells.append(" ".join(l.text for l in cl))
                alt.append(cells + [""] * (ncols - len(cells)))
            alt = [r for r in alt if any(r)]
            if len(alt) == len(grid):
                grid = alt
        except Exception:
            pass
        try:
            r0 = t.rows[0]
            head = [l for l in inside if r0.bbox[1] - 2 <= (l.bbox[1] + l.bbox[3]) / 2 <= r0.bbox[3] + 2]
            widths = [c[2] - c[0] for c in r0.cells if c]
            widths = widths if len(widths) == ncols else None
        except Exception:
            head, widths = [], None
        fonts = [l.font for l in inside if l.font]
        text = "\n".join(" | ".join(r) for r in grid)
        out.append(Block(
            type=TABLE, text=text, rows=grid, bbox=(x0, y0, x1, y1),
            size=round(sum(l.size for l in inside) / len(inside), 1),
            header_bold=bool(head) and all(l.bold for l in head),
            font=Counter(fonts).most_common(1)[0][0] if fonts else None,
            flags=validators.flags_para(text), col_widths=widths))
    return out, lines


def _digital_rules(page):
    """Linhas horizontais vetoriais do PDF: [(x0, y, x1)] em pt."""
    rules = []
    try:
        for d in page.get_drawings():
            for it in d["items"]:
                if it[0] == "l":
                    p1, p2 = it[1], it[2]
                    if abs(p1.y - p2.y) < 1.0 and abs(p1.x - p2.x) > 40:
                        rules.append((min(p1.x, p2.x), p1.y, max(p1.x, p2.x)))
                elif it[0] == "re":
                    r = it[1]
                    if r.height <= 2.0 and r.width > 40:
                        rules.append((r.x0, (r.y0 + r.y1) / 2, r.x1))
    except Exception:
        pass
    return rules


def _is_digital(page: "pymupdf.Page") -> bool:
    return len(page.get_text().strip()) >= MIN_DIGITAL_CHARS


# ------------------------------------------------------------------ carregadores
def load_pdf(path: str, assets: str, ocr: Optional[OcrEngine] = None,
             progress: Optional[Callable[[str], None]] = None) -> Document:
    doc = Document(source_path=path)
    with pymupdf.open(path) as pdf:
        ocr = ocr or OcrEngine()
        for i, page in enumerate(pdf, start=1):
            if progress:
                progress(f"Página {i}/{len(pdf)}")
            w, h = page.rect.width, page.rect.height
            preview = os.path.join(assets, f"page_{i}.png")
            page.get_pixmap(dpi=PREVIEW_DPI).save(preview)
            notes: List[str] = []
            if _is_digital(page):
                tblocks, rest = _digital_tables(page, _digital_lines(page))
                blocks = build_blocks(rest, w, h, notes) + tblocks
                attach_rules(blocks, _digital_rules(page))
                blocks += _digital_images(page, assets, i)
                src = "digital"
            else:
                scan = os.path.join(assets, f"scan_{i}.png")
                big = page.rect.width > 1.15 * A4_W                 # A3 etc.: lê em resolução menor, entrega em A4
                dpi = int(OCR_DPI * A4_W / page.rect.width) if big else OCR_DPI
                pix = page.get_pixmap(dpi=dpi)
                pix.save(scan)
                # Mantém A4 também para scans horizontais, antes/depois da rotação OCR.
                k = min(max(A4_W, A4_H) / max(pix.width, pix.height),
                        min(A4_W, A4_H) / min(pix.width, pix.height))
                lines, imgs, final, (pw, ph), rules = scan_page(ocr, scan, assets, f"p{i}", k, notes)
                w, h = pw * k, ph * k
                quality_note(lines, notes)
                blocks = build_blocks(lines, w, h, notes, scan=True)
                attach_rules(blocks, rules)
                flag_suspicious(blocks)
                blocks += imgs
                preview, src = final, "scan"
                if not blocks:
                    notes.append("nenhum texto reconhecido.")
            blocks.sort(key=lambda b: (b.bbox[1], b.bbox[0]))
            absorb_notes(doc, notes, f"Página {i}: ")
            doc.pages.append(Page(i, w, h, src, blocks, preview))
    mark_running(doc)
    fix_page_refs(doc)
    validators.flag_similar_names(doc)
    return doc


def load_image(path: str, assets: str, ocr: Optional[OcrEngine] = None,
               progress: Optional[Callable[[str], None]] = None) -> Document:
    from PIL import Image, ImageOps

    ocr = ocr or OcrEngine()
    doc = Document(source_path=path)
    img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")   # rotação de celular
    work = os.path.join(assets, "scan_1.png")
    img.save(work)
    scale = min(max(A4_W,A4_H) / max(img.size), min(A4_W,A4_H) / min(img.size))   # a foto inteira cabe numa página A4
    if progress:
        progress("Página 1/1 · Reconhecendo texto")
    notes: List[str] = []
    lines, imgs, final, (pw, ph), rules = scan_page(ocr, work, assets, "imagem", scale, notes)
    w, h = (A4_H, A4_W) if pw > ph else (A4_W, A4_H)
    quality_note(lines, notes)
    blocks = build_blocks(lines, w, h, notes, scan=True, drop_pagenum=False)
    attach_rules(blocks, rules)
    flag_suspicious(blocks)
    blocks = sorted(blocks + imgs, key=lambda b: (b.bbox[1], b.bbox[0]))
    if not blocks:
        notes.append("nenhum texto reconhecido.")
    absorb_notes(doc, notes, "")
    doc.pages.append(Page(1, w, h, "scan", blocks, final, [pw*scale, ph*scale]))
    fix_page_refs(doc)
    validators.flag_similar_names(doc)
    return doc


def load_document(path: str, assets: str, ocr: Optional[OcrEngine] = None,
                  progress: Optional[Callable[[str], None]] = None) -> Document:
    os.makedirs(assets, exist_ok=True)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return load_pdf(path, assets, ocr, progress)
    if ext in IMAGE_EXTS:
        return load_image(path, assets, ocr, progress)
    raise ValueError(f"Formato não suportado: {ext}")
