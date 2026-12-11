"""Detecção de regiões gráficas (logotipos, carimbos, assinaturas) em páginas escaneadas.

Ideia: tudo que é "tinta" fora das caixas de texto do OCR e forma uma mancha
compacta e grande o bastante é tratado como imagem.
"""
from __future__ import annotations

from typing import List, Sequence, Tuple

import numpy as np

BBox = Tuple[float, float, float, float]


def signature_regions(img_rgb, text_boxes, texts, confidences=None, black_regions=None):
    """Tinta azul em contexto de assinatura, antes de mascarar o OCR.

    A confiança de reconhecimento não distingue uma assinatura de um nome
    impresso. As caixas OCR são apenas sementes; os componentes de tinta
    completos determinam os limites, inclusive hastes e floreios fora delas.
    Campos manuscritos do corpo do formulário continuam editáveis.
    """
    import cv2
    import re
    f, small, _ = _prep(img_rgb)
    h, w = small.shape[:2]
    bg = cv2.medianBlur(cv2.dilate(small, np.ones((7, 7), np.uint8)), 31)
    norm = cv2.divide(small, np.maximum(bg, 1), scale=255).astype(np.int16)
    pen = ((norm[..., 2] - norm[..., 0] > 12) &
           (norm[..., 2] - norm[..., 1] > 4) & (norm.min(axis=2) < 235)).astype(np.uint8)
    joined = cv2.dilate(pen, np.ones((3, max(3, int(w * .009))), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(joined, 8)
    boxes = [tuple(v * f for v in b) for b in text_boxes]
    heights = [b[3] - b[1] for b in boxes]
    mh = float(np.median(heights)) if heights else w * .015
    label = re.compile(r'^(?:vendedor[a]?|comprador[a]?|esposa|esposo|testemunhas?|locador[a]?|'
                       r'locat[áa]ri[oa]|fiador[a]?|assinatura|contratante|contratad[oa]|aluno\s*\(a\)|escola virtual)\s*:?$', re.I)
    anchors = [b for b,t in zip(boxes,texts) if label.match(t.strip())]
    headings = [b[3] for b,t in zip(boxes,texts) if re.match(r'^\s*(?:\d+[.)]?\s*)?ASSINATURAS\s*$',t,re.I)]
    def in_context(b):
        return (any(b[1] >= y and b[1]-y < .2*h for y in headings) or
                any((min(b[2],a[2]+.65*w)-max(b[0],a[0]) > 0 and
                     abs((b[1]+b[3]-a[1]-a[3])/2) < 2.5*mh) for a in anchors))

    seeds = []
    for index,b in enumerate(boxes):
        x0,y0,x1,y1 = [int(v) for v in b]
        roi = pen[max(0,y0):min(h,y1+1), max(0,x0):min(w,x1+1)]
        if roi.size == 0:
            continue
        # Em preto, apenas regiões altas, pouco legíveis e próximas de rótulos.
        # Texto impresso confiante nunca é convertido por esta regra.
        black_candidate = (confidences is not None and confidences[index] < .80
                           and y1-y0 > 1.35*mh and x1-x0 > 3*mh and
                           (in_context(b) or any(abs((b[1]+b[3]-a[1]-a[3])/2)<5*mh for a in anchors)))
        if roi.sum() < max(5, .008 * roi.size) and not black_candidate:
            continue
        if in_context(b) or black_candidate:
            seeds.append(b)
            if black_candidate and roi.sum() < max(5,.008*roi.size) and black_regions is not None:
                black_regions.append(tuple(float(v/f) for v in b))
    # Uma assinatura ilegível pode nem gerar uma caixa OCR.
    for x,y,bw,bh,area in stats[1:]:
        b=(float(x),float(y),float(x+bw),float(y+bh))
        if bw > .025*w and bh > .006*w and area > 15 and in_context(b):
            seeds.append(b)
    # Cresce cada semente por componentes inteiros, nunca pela caixa do OCR.
    out=[]
    for b in seeds:
        x0,y0,x1,y1=b
        for _ in range(n):
            old=(x0,y0,x1,y1)
            for x,y,bw,bh,area in stats[1:]:
                if area < 6 or bw < 3 or bh < 2:
                    continue
                if x <= x1+2 and x+bw >= x0-2 and y <= y1+2 and y+bh >= y0-2:
                    x0,y0,x1,y1=min(x0,x),min(y0,y),max(x1,x+bw),max(y1,y+bh)
            if old == (x0,y0,x1,y1):
                break
        if x1-x0 > .04*w:
            out.append((max(0,(x0-3)/f),max(0,(y0-3)/f),min(w,(x1+3))/f,min(h,(y1+3))/f))
    return out


def detect(img_rgb: np.ndarray, text_boxes: Sequence[BBox]) -> List[BBox]:
    """Retorna caixas (px, na escala da imagem recebida) de regiões gráficas."""
    import cv2

    H, W = img_rgb.shape[:2]
    f = min(1.0, 1000.0 / W)
    small = cv2.resize(img_rgb, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f < 1 else img_rgb
    h, w = small.shape[:2]

    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    bg = cv2.medianBlur(cv2.dilate(gray, np.ones((5, 5), np.uint8)), 31)
    norm = cv2.divide(gray, np.maximum(bg, 1), scale=255)
    ink = ((norm < 205) | ((hsv[..., 1] > 70) & (hsv[..., 2] > 60))).astype(np.uint8)

    mask = np.zeros((h, w), np.uint8)
    for x0, y0, x1, y1 in text_boxes:
        cv2.rectangle(mask, (int(x0 * f), int(y0 * f)), (int(x1 * f), int(y1 * f)), 1, -1)
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8))
    ink[mask > 0] = 0

    k = max(3, int(0.006 * w))
    ink = cv2.dilate(ink, np.ones((k, k), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)

    out: List[BBox] = []
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        if min(bw, bh) < 0.03 * w:                    # linhas, pontos, marcadores
            continue
        if bw > 0.6 * w or bh > 0.30 * h or bw * bh > 0.15 * w * h:   # grande demais p/ ser logo/carimbo/assinatura
            continue
        if area / float(bw * bh) < 0.12:              # arestas finas e diagonais
            continue
        inside = sum(1 for a, b, c, d in text_boxes
                     if x <= (a + c) / 2 * f <= x + bw and y <= (b + d) / 2 * f <= y + bh)
        if inside >= 4:                               # grade de tabela, não imagem
            continue
        out.append((x / f, y / f, (x + bw) / f, (y + bh) / f))
    return out


def _prep(img_rgb):
    import cv2
    H, W = img_rgb.shape[:2]
    f = min(1.0, 1000.0 / W)
    small = cv2.resize(img_rgb, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f < 1 else img_rgb
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    bg = cv2.medianBlur(cv2.dilate(gray, np.ones((5, 5), np.uint8)), 31)
    return f, small, cv2.divide(gray, np.maximum(bg, 1), scale=255)


def find_rules(img_rgb: np.ndarray, text_boxes: Sequence[BBox]):
    """Linhas horizontais longas (campos de formulário, sublinhados). Devolve [(x0, y, x1)] em px."""
    import cv2

    f, small, norm = _prep(img_rgb)
    h, w = norm.shape
    ink = ((norm < 225)).astype(np.uint8) * 255
    kw = max(15, int(0.10 * w))
    hor = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (kw, 1)))
    n, _, stats, _ = cv2.connectedComponentsWithStats(hor, connectivity=8)
    segs = []
    for i in range(1, n):
        x, y, bw, bh, _ = stats[i]
        if bw >= 0.10 * w and bh <= max(6, 0.006 * h) and 3 < y < h - 4:
            segs.append([float(x), y + bh / 2.0, float(x + bw)])
    segs.sort(key=lambda s: (round(s[1] / 4), s[0]))
    merged = []
    for s in sorted(segs, key=lambda s: (s[1], s[0])):         # junta pedaços da mesma linha (foto inclinada)
        for m in merged:
            if abs(s[1] - m[1]) <= 6 and s[0] - m[2] <= 0.04 * w and m[0] - s[2] <= 0.04 * w:
                m[0], m[2], m[1] = min(m[0], s[0]), max(m[2], s[2]), (m[1] + s[1]) / 2
                break
        else:
            merged.append(list(s))
    out = []
    for x0, y, x1 in merged:
        if x1 - x0 < 0.12 * w:
            continue
        crosses = any(min(x1, b[2] * f) - max(x0, b[0] * f) > 0 and
                      b[1] * f + 0.3 * (b[3] - b[1]) * f < y < b[3] * f - 0.3 * (b[3] - b[1]) * f
                      for b in text_boxes)                      # passa por dentro do texto: não é sublinhado
        if not crosses:
            out.append((x0 / f, y / f, x1 / f))
    return out


def expand_ink_regions(arr, regions):
    """Expande recortes até o fim dos componentes coloridos que os atravessam."""
    import cv2
    rgb=arr.astype(np.int16)
    mask=((rgb[...,2]-rgb[...,0]>18)&(rgb[...,2]-rgb[...,1]>8)).astype(np.uint8)
    n,_,stats,_=cv2.connectedComponentsWithStats(cv2.dilate(mask,np.ones((3,3),np.uint8)),8)
    result=[]
    for box in regions:
        x0,y0,x1,y1=box
        for _ in range(n):
            old=(x0,y0,x1,y1)
            for x,y,w,h,area in stats[1:]:
                if area<8 or area>.1*arr.shape[0]*arr.shape[1]: continue
                if x<x1 and x+w>x0 and y<y1 and y+h>y0:
                    x0,y0,x1,y1=min(x0,x),min(y0,y),max(x1,x+w),max(y1,y+h)
            if old==(x0,y0,x1,y1): break
        result.append((float(x0),float(y0),float(x1),float(y1)))
    return result
