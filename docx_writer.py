"""Gera o arquivo Word editável a partir do Document."""
from __future__ import annotations

import difflib
import os
import re
from collections import Counter
from typing import List, Optional, Tuple

from docx import Document as WordDoc
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX, WD_LINE_SPACING, WD_TAB_ALIGNMENT
from docx.enum.table import WD_ROW_HEIGHT_RULE
from docx.enum.section import WD_SECTION_START, WD_ORIENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from .model import Document, IMAGE, TITLE, LIST_ITEM, TABLE, PARAGRAPH

_ALIGN = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
}
RE_BULLET = re.compile(r"^\s*(?:[•●▪■◦*·]\s*|[-–—]\s+)")
RE_NUM = re.compile(r"^[\d\.\,\s%R\$]+$")
RE_PAGENUM = re.compile(r"^\s*((?:p[áa]gina|folha)\s+)?\d+(\s+de\s+\d+)?\s*$|^\s*[-–]?\s*\d+\s*[-–]?\s*$", re.I)
SHORT_PAGE = 0.30        # sobra > 30% da página: o original terminava ali -> quebra de página
DEFAULT_FONT = "Times New Roman"


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def word_font(name: Optional[str], default: str = DEFAULT_FONT) -> str:
    """Traduz o nome da fonte do PDF para uma fonte que existe no Word."""
    if not name:
        return default
    low = re.sub(r"^[A-Z]{6}\+", "", name).lower().replace(" ", "").replace("-", "").replace("_", "")
    for key, out in (("courier", "Courier New"), ("mono", "Courier New"), ("consolas", "Consolas"),
                     ("calibri", "Calibri"), ("carlito", "Calibri"), ("cambria", "Cambria"),
                     ("georgia", "Georgia"), ("verdana", "Verdana"), ("tahoma", "Tahoma"),
                     ("trebuchet", "Trebuchet MS"), ("garamond", "Garamond"),
                     ("times", "Times New Roman"), ("liberationserif", "Times New Roman"),
                     ("dejavuserif", "Times New Roman"), ("serif", "Times New Roman"),
                     ("arial", "Arial"), ("helvetica", "Arial"), ("liberationsans", "Arial"),
                     ("dejavusans", "Arial"), ("sans", "Arial"), ("segoe", "Segoe UI"),
                     ("roboto", "Arial"), ("opensans", "Arial")):
        if key in low:
            return out
    return default


def _set_font(run, name: str):
    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.append(fonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(attr), name)


def _field(paragraph, instr: str, size: float, font: str):
    """Insere um campo do Word (PAGE / NUMPAGES)."""
    run = paragraph.add_run()
    _set_font(run, font)
    run.font.size = Pt(size)
    for kind in ("begin", None, "separate", "text", "end"):
        if kind is None:
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = f" {instr} "
        elif kind == "text":
            el = OxmlElement("w:t")
            el.text = "1"
        else:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), kind)
        run._r.append(el)


def _emit(p, text: str, font: str, auto: bool):
    """Escreve o texto; numeração de página vira campo automático."""
    if auto and RE_PAGENUM.match(text):
        parts = re.split(r"(\d+)", text)
        nums = [i for i, x in enumerate(parts) if x.isdigit()]
        for i, x in enumerate(parts):
            if i in nums:
                _field(p, "PAGE" if i == nums[0] else "NUMPAGES", 9, font)
            elif x:
                r = p.add_run(x)
                _set_font(r, font)
                r.font.size = Pt(9)
    elif text:
        r = p.add_run(text)
        _set_font(r, font)
        r.font.size = Pt(9)


def _fill_running(container, items, font: str, text_w: float):
    """Cabeçalho/rodapé do Word (itens: [texto, alinhamento, modo, texto_direita])."""
    first = True
    for it in items:
        text, align = it[0], it[1]
        mode = it[2] if len(it) > 2 else "auto"
        right = it[3] if len(it) > 3 else ""
        p = container.paragraphs[0] if first else container.add_paragraph()
        first = False
        p.alignment = _ALIGN.get(align, WD_ALIGN_PARAGRAPH.LEFT)
        if mode == "split":
            ts = p.paragraph_format.tab_stops           # limpa as paradas do estilo e põe uma à direita
            ts.add_tab_stop(Pt(234), WD_TAB_ALIGNMENT.CLEAR)
            ts.add_tab_stop(Pt(468), WD_TAB_ALIGNMENT.CLEAR)
            ts.add_tab_stop(Pt(text_w), WD_TAB_ALIGNMENT.RIGHT)
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            _emit(p, text, font, True)
            p.add_run("\t")
            _emit(p, right, font, True)
        else:
            _emit(p, text, font, mode != "static")


def _runs_for(b, text: str) -> List[Tuple[str, str]]:
    """[(trecho, cor)] aproveitando a cor da tinta lida no original; funciona mesmo após edição do texto."""
    segs = b.segments
    if not segs or not any(c for _, c in segs) or len(text) > 3000:
        return [(text, "")]
    src = "".join(t for t, _ in segs)
    cols = [c for t, c in segs for _ in t]
    out = [""] * len(text)
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, src, text, autojunk=False).get_opcodes():
        if tag == "equal":
            out[j1:j2] = cols[i1:i2]
        elif tag in ("replace", "insert") and cols:
            fill = cols[i1] if tag == "replace" and i1 < len(cols) else cols[max(i1 - 1, 0)]
            out[j1:j2] = [fill] * (j2 - j1)
    runs: List[Tuple[str, str]] = []
    for ch, col in zip(text, out):
        if runs and runs[-1][1] == col:
            runs[-1] = (runs[-1][0] + ch, col)
        else:
            runs.append((ch, col))
    return runs or [(text, "")]


_PBDR_AFTER = ("w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap", "w:overflowPunct",
               "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:adjustRightInd",
               "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing", "w:mirrorIndents",
               "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment", "w:textboxTightWrap",
               "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange")


def _borders(p, top: bool = False, bottom: bool = False):
    """Linha fina acima/abaixo do parágrafo (campo de formulário, sublinhado, linha de assinatura)."""
    ppr = p._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    for side, on in (("top", top), ("bottom", bottom)):
        if not on:
            continue
        el = OxmlElement(f"w:{side}")
        for k, v in (("w:val", "single"), ("w:sz", "4"), ("w:space", "1"), ("w:color", "7F7F7F")):
            el.set(qn(k), v)
        bdr.append(el)
    ppr.insert_element_before(bdr, *_PBDR_AFTER)


def _anchor_picture(run, x_pt: float, y_pt: float):
    """Transforma a figura em objeto flutuante: x = distância da borda da página, y = do topo do parágrafo."""
    drawing = run._r.find(qn("w:drawing"))
    inline = drawing.find(qn("wp:inline"))
    anchor = OxmlElement("wp:anchor")
    for k, v in (("distT", "0"), ("distB", "0"), ("distL", "114300"), ("distR", "114300"),
                 ("simplePos", "0"), ("relativeHeight", "251658240"), ("behindDoc", "1"),
                 ("locked", "0"), ("layoutInCell", "0"), ("allowOverlap", "1")):
        anchor.set(k, v)
    sp = OxmlElement("wp:simplePos")
    sp.set("x", "0")
    sp.set("y", "0")
    anchor.append(sp)
    for tag, rel, val in (("wp:positionH", "page", x_pt), ("wp:positionV", "paragraph", y_pt)):
        pos = OxmlElement(tag)
        pos.set("relativeFrom", rel)
        off = OxmlElement("wp:posOffset")
        off.text = str(int(val * 12700))
        pos.append(off)
        anchor.append(pos)
    anchor.append(inline.find(qn("wp:extent")))
    ee = OxmlElement("wp:effectExtent")
    for k in ("l", "t", "r", "b"):
        ee.set(k, "0")
    anchor.append(ee)
    anchor.append(OxmlElement("wp:wrapNone"))          # atrás do texto: não desloca nada, como no papel
    anchor.append(inline.find(qn("wp:docPr")))
    cnv = inline.find(qn("wp:cNvGraphicFramePr"))
    if cnv is not None:
        anchor.append(cnv)
    anchor.append(inline.find(qn("a:graphic")))
    drawing.replace(inline, anchor)


SIGNATURE_KINDS = {"assinatura_provavel", "carimbo_ou_selo", "anotacao_manuscrita"}


def _without_ink(page):
    """Cópia rasa da página sem as imagens de assinatura, carimbo/selo e anotação à mão."""
    import copy
    q = copy.copy(page)
    q.blocks = [b for b in page.blocks if not (b.type == IMAGE and SIGNATURE_KINDS & set(b.flags))]
    return q


def _plan_images(page):
    """Decide quais imagens flutuam: ao lado de texto, ou na mesma linha de outra imagem
    (a mais à esquerda da fileira fica no fluxo; as demais flutuam ao lado dela)."""
    text = [b for b in page.blocks if b.type not in (IMAGE, TABLE) and (b.text or "").strip()]
    imgs = sorted((b for b in page.blocks if b.type == IMAGE and b.image_path),
                  key=lambda b: (b.bbox[1], b.bbox[0]))
    plan, loose = {}, []
    for im in imgs:
        h = im.bbox[3] - im.bbox[1]
        tgt = None
        for tb in text:                                   # 1) texto vizinho na mesma altura
            ov = min(im.bbox[3], tb.bbox[3]) - max(im.bbox[1], tb.bbox[1])
            if ov >= 0.35 * min(h, tb.bbox[3] - tb.bbox[1]):
                tgt = tb                                  # ao lado OU por cima do texto: fica atrás dele
                break
        plan[id(im)] = tgt
        if tgt is None:
            loose.append(im)
    rows = []                                             # 2) imagens soltas na mesma linha (logos)
    for im in loose:
        for r in rows:
            o = r[0]
            ov = min(im.bbox[3], o.bbox[3]) - max(im.bbox[1], o.bbox[1])
            if ov >= 0.5 * min(im.bbox[3] - im.bbox[1], o.bbox[3] - o.bbox[1]):
                r.append(im)
                break
        else:
            rows.append([im])
    for r in rows:
        host = min(r, key=lambda b: b.bbox[0])
        for im in r:
            if im is not host:
                plan[id(im)] = host
    return plan


def _ink_groups(page):
    """Componentes locais de tinta e legendas que devem se mover juntos no Word.

    Agrupa pelo espaço da página, sem limite de quantidade de assinantes.
    Blocos grandes do corpo não entram só por estarem ao lado de um carimbo.
    """
    groups = [[b] for b in page.blocks if b.type == IMAGE and b.image_path
              and os.path.exists(b.image_path) and SIGNATURE_KINDS.intersection(b.flags)]
    def bounds(group):
        return (min(b.bbox[0] for b in group), min(b.bbox[1] for b in group),
                max(b.bbox[2] for b in group), max(b.bbox[3] for b in group))
    changed = True
    while changed:
        changed = False
        for i,g in enumerate(groups):
            a=bounds(g)
            for j in range(i+1,len(groups)):
                b=bounds(groups[j])
                if (max(a[0]-b[2],b[0]-a[2],0) < (.55 if page.width > page.height else .10)*page.width and
                        max(a[1]-b[3],b[1]-a[3],0) < 16):
                    g.extend(groups.pop(j))
                    changed=True
                    break
            if changed: break
    assigned=set()
    result=[]
    for group in groups:
        a=bounds(group)
        for b in page.blocks:
            if b.type == IMAGE or id(b) in assigned or not b.text.strip(): continue
            bb=b.bbox
            # Nomes e papéis imediatamente abaixo também pertencem ao grupo.
            overlap=min(a[3],bb[3])-max(a[1],bb[1])
            below=0 <= bb[1]-a[3] <= 18
            overlap_x=min(a[2]+12,bb[2])-max(a[0]-12,bb[0])
            if (bb[3]-bb[1] <= 45 and (overlap > 0 or below)
                    and overlap_x >= .6*max(1,bb[2]-bb[0])):
                group.append(b)
                assigned.add(id(b))
        # Um carimbo isolado ao lado do corpo mantém o comportamento de sobreposição.
        if any(b.type != IMAGE for b in group) or len(group)>1:
            result.append((bounds(group),group))
    return result


def write_docx(doc: Document, out_path: str, highlight_uncertain: bool = True,
               append_originals: bool = False, low_conf: float = 0.80,
               default_font: str = DEFAULT_FONT, include_signatures: bool = True) -> None:
    word = WordDoc()
    if not doc.pages:
        raise ValueError("O documento não contém páginas.")

    def same_size(a, b):
        return abs(a.width-b.width) < 1 and abs(a.height-b.height) < 1

    def setup_section(section, index):
        first = doc.pages[index]
        section.orientation = WD_ORIENT.LANDSCAPE if first.width > first.height else WD_ORIENT.PORTRAIT
        section.page_width, section.page_height = Pt(first.width), Pt(first.height)
        # Margens compartilhadas apenas entre páginas consecutivas do mesmo tamanho.
        peers = []
        for page in doc.pages[index:]:
            if not same_size(first, page):
                break
            peers.extend(b for b in page.blocks if b.type != IMAGE)
        left = _clamp(min((b.bbox[0] for b in peers), default=56), 28, 150)
        right = _clamp(first.width-max((b.bbox[2] for b in peers), default=first.width-56), 28, 150)
        section.left_margin, section.right_margin = Pt(left), Pt(right)
        section.top_margin = section.bottom_margin = Pt(50)
        if first.source == 'scan' and first.blocks:
            section.top_margin = Pt(_clamp(min(b.bbox[1] for b in first.blocks),18,50))
            section.bottom_margin = Pt(_clamp(first.height-max(b.bbox[3] for b in first.blocks),18,50))
        return left, right, first.width-left-right

    sec = word.sections[0]
    left_m, right_m, text_w = setup_section(sec, 0)
    body = [b for _, b in doc.all_blocks() if b.type != IMAGE]

    used = Counter(b.font for b in body if b.font)
    if used:                                   # PDF digital: mantém a fonte original como padrão
        default_font = word_font(used.most_common(1)[0][0], default_font)
    style = word.styles["Normal"]
    style.font.name = default_font
    style.paragraph_format.space_after = Pt(0)
    style.paragraph_format.space_before = Pt(0)

    if doc.header:
        _fill_running(sec.header, doc.header, default_font, text_w)
    if doc.footer:
        _fill_running(sec.footer, doc.footer, default_font, text_w)

    def style_run(run, b, text_font, color: str = ""):
        _set_font(run, text_font)
        run.font.size = Pt(_clamp(b.size, 8, 24))
        run.bold = b.bold or b.type == TITLE
        if color:
            run.font.color.rgb = RGBColor.from_string(color.lstrip("#").upper())
        if highlight_uncertain and (b.conf < low_conf or any("invalido" in f for f in b.flags)):
            run.font.highlight_color = WD_COLOR_INDEX.YELLOW

    def add_runs(par, b, text, text_font):
        for t, col in _runs_for(b, text):
            style_run(par.add_run(t), b, text_font, col)

    def add_ink_group(page, bounds, members, gap):
        """Um contêiner sem bordas: tinta e texto editável compartilham a mesma origem.

        A altura original é reservada e a linha não pode ser dividida entre páginas.
        Isso evita ancorar uma imagem alta a uma legenda que muda de posição.
        """
        top, bottom = bounds[1], bounds[3]
        spacer = word.add_paragraph()
        spacer.paragraph_format.space_before = Pt(gap)
        spacer.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        spacer.paragraph_format.line_spacing = Pt(1)
        spacer.paragraph_format.keep_with_next = True
        table=word.add_table(rows=1,cols=1)
        table.autofit=False
        table.columns[0].width=Pt(text_w)
        pr=table._tbl.tblPr
        borders=OxmlElement('w:tblBorders')
        for name in ('top','left','bottom','right','insideH','insideV'):
            el=OxmlElement('w:'+name); el.set(qn('w:val'),'nil'); borders.append(el)
        pr.append(borders)
        margins=OxmlElement('w:tblCellMar')
        for name in ('top','left','bottom','right'):
            el=OxmlElement('w:'+name); el.set(qn('w:w'),'0'); el.set(qn('w:type'),'dxa'); margins.append(el)
        pr.append(margins)
        row=table.rows[0]
        row.height=Pt(bottom-top)
        row.height_rule=WD_ROW_HEIGHT_RULE.AT_LEAST
        row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
        cell=row.cells[0]
        host=cell.paragraphs[0]
        host.paragraph_format.line_spacing_rule=WD_LINE_SPACING.EXACTLY
        host.paragraph_format.line_spacing=Pt(1)
        host.paragraph_format.keep_with_next=True
        # Tamanho e coordenadas referem-se ao MESMO recorte, incluindo sua margem.
        for im in members:
            if im.type != IMAGE: continue
            run=host.add_run()
            run.add_picture(im.image_path,width=Pt(im.bbox[2]-im.bbox[0]))
            _anchor_picture(run,im.bbox[0],im.bbox[1]-top)
        texts=sorted((b for b in members if b.type != IMAGE),key=lambda b:(b.bbox[1],b.bbox[0]))
        rows=[]
        for b in texts:
            if rows and abs(rows[-1][0].bbox[1]-b.bbox[1]) < .45*min(b.bbox[3]-b.bbox[1],rows[-1][0].bbox[3]-rows[-1][0].bbox[1]):
                rows[-1].append(b)
            else: rows.append([b])
        cursor=top+1
        for visual_row in rows:
            p=cell.add_paragraph()
            y=min(b.bbox[1] for b in visual_row)
            height=max(b.bbox[3] for b in visual_row)-y
            p.paragraph_format.space_before=Pt(max(0,y-cursor))
            p.paragraph_format.line_spacing_rule=WD_LINE_SPACING.EXACTLY
            p.paragraph_format.line_spacing=Pt(height)
            p.paragraph_format.keep_with_next=True
            for b in sorted(visual_row,key=lambda b:b.bbox[0]):
                x=max(0,b.bbox[0]-left_m)
                if x>0:
                    p.paragraph_format.tab_stops.add_tab_stop(Pt(x),WD_TAB_ALIGNMENT.LEFT)
                    p.add_run('\t')
                add_runs(p,b,b.text,word_font(b.font,default_font))
            cursor=max(cursor,y)+height
        cell.paragraphs[-1].paragraph_format.keep_with_next=False

    last_par = None           # parágrafo "aberto" no fim da página anterior (para juntar)
    prev_bottom: Optional[float] = 50.0
    for pi, page in enumerate(doc.pages):
        if pi and not same_size(doc.pages[pi-1], page):
            sec = word.add_section(WD_SECTION_START.NEW_PAGE)
            left_m, right_m, text_w = setup_section(sec, pi)
            if doc.header:
                sec.header.is_linked_to_previous = False
                _fill_running(sec.header, doc.header, default_font, text_w)
            if doc.footer:
                sec.footer.is_linked_to_previous = False
                _fill_running(sec.footer, doc.footer, default_font, text_w)
            last_par, prev_bottom = None, sec.top_margin.pt
        first_on_page = True
        if not include_signatures:                      # contrato para reaproveitar: sem assinaturas antigas
            page = _without_ink(page)
        plan = _plan_images(page)
        groups = _ink_groups(page)
        group_of = {id(b): (bbox,members) for bbox,members in groups for b in members}
        emitted_groups=set()
        para_of, deferred = {}, []
        for b in page.blocks:
            if id(b) in group_of:
                bbox,members=group_of[id(b)]
                key=id(members)
                if key not in emitted_groups:
                    gap=8.0 if prev_bottom is None else _clamp(bbox[1]-prev_bottom,0,28)
                    add_ink_group(page,bbox,members,gap)
                    prev_bottom,last_par,first_on_page=bbox[3],None,False
                    emitted_groups.add(key)
                continue
            gap = 8.0 if prev_bottom is None else _clamp(b.bbox[1] - prev_bottom, 0, 28)
            font = word_font(b.font, default_font)

            if b.type == IMAGE and b.image_path and os.path.exists(b.image_path):
                if plan.get(id(b)) is not None:               # flutua: entra depois, junto do vizinho
                    deferred.append((b, plan[id(b)]))
                    continue
                p = word.add_paragraph()
                para_of[id(b)] = p
                p.paragraph_format.space_before = Pt(gap)
                cx = (b.bbox[0] + b.bbox[2]) / 2 / page.width
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                p.paragraph_format.left_indent = Pt(max(0,b.bbox[0]-left_m))
                p.add_run().add_picture(b.image_path, width=Pt(_clamp(b.bbox[2] - b.bbox[0], 12, text_w)))
                prev_bottom, last_par, first_on_page = b.bbox[3], None, False
                continue

            if b.type == TABLE and b.rows:
                spacer = word.add_paragraph()            # respiro antes da tabela
                spacer.paragraph_format.space_before = Pt(gap)
                spacer.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
                spacer.paragraph_format.line_spacing = Pt(3)
                ncols = max(len(r) for r in b.rows)
                t = word.add_table(rows=len(b.rows), cols=ncols)
                t.style = "Table Grid"
                t.autofit = False
                if b.col_widths and len(b.col_widths) == ncols and sum(b.col_widths) > 0:
                    total = min(b.bbox[2] - b.bbox[0], text_w)
                    k = total / sum(b.col_widths)
                    need = [max((len(r[ci]) for r in b.rows if ci < len(r)), default=1)
                            * _clamp(b.size, 8, 16) * 0.55 + 16 for ci in range(ncols)]
                    widths = [max(w * k, n) for w, n in zip(b.col_widths, need)]
                    if sum(widths) > text_w:               # cabe na página: reduz proporcionalmente
                        widths = [w * text_w / sum(widths) for w in widths]
                    for ci, w in enumerate(widths):
                        t.columns[ci].width = Pt(w)
                        for row in t.rows:
                            row.cells[ci].width = Pt(w)
                for ri, row in enumerate(b.rows):
                    for ci in range(ncols):
                        txt = row[ci] if ci < len(row) else ""
                        para = t.cell(ri, ci).paragraphs[0]
                        para.paragraph_format.space_before = Pt(2)
                        para.paragraph_format.space_after = Pt(2)
                        run = para.add_run(txt)
                        _set_font(run, font)
                        run.font.size = Pt(_clamp(b.size, 8, 16))
                        run.bold = bool(b.header_bold and ri == 0)
                        if txt and RE_NUM.match(txt) and ci > 0:
                            para.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                prev_bottom, last_par, first_on_page = b.bbox[3], None, False
                continue

            text = b.text
            # parágrafo que atravessa a quebra de página original: junta em vez de partir a frase
            if (first_on_page and last_par is not None and b.type == PARAGRAPH
                    and text[:1].islower()):
                add_runs(last_par, b, " " + text, font)
                para_of[id(b)] = last_par
                prev_bottom, first_on_page = b.bbox[3], False
                last_par = last_par if not re.search(r"[.:;!?»”\")]\s*$", text) else None
                continue

            if b.type == LIST_ITEM and b.list_kind == "bullet":
                p = word.add_paragraph(style="List Bullet")
                text = RE_BULLET.sub("", text)
            else:
                p = word.add_paragraph()
                if b.type == LIST_ITEM:                  # numerada: mantém a numeração original
                    p.paragraph_format.left_indent = Pt(18)
                    p.paragraph_format.first_line_indent = Pt(-18)
            p.alignment = _ALIGN.get(b.align, WD_ALIGN_PARAGRAPH.LEFT)
            p.paragraph_format.space_before = Pt(gap)
            add_runs(p, b, text, font)
            if b.rule_below or b.rule_above:
                _borders(p, top=b.rule_above, bottom=b.rule_below)
                if b.rule_span:
                    rx0, rx1 = b.rule_span
                    right_edge = page.width - right_m
                    if b.rule_above and (rx1 - rx0) < 0.7 * text_w:          # linha de assinatura:
                        p.paragraph_format.left_indent = Pt(max(0.0, rx0 - left_m))   # a linha vale pelo recuo
                        p.paragraph_format.right_indent = Pt(max(0.0, right_edge - rx1))
                        centered = abs((b.bbox[0] + b.bbox[2]) / 2 - (rx0 + rx1) / 2) <= 0.2 * (rx1 - rx0)
                        p.alignment = WD_ALIGN_PARAGRAPH.CENTER if centered else WD_ALIGN_PARAGRAPH.LEFT
                    else:                                                     # campo: a linha termina onde terminava,
                        eff = max(rx1, b.bbox[2])                             # sem nunca estreitar o texto
                        if right_edge - eff > 8:
                            p.paragraph_format.right_indent = Pt(right_edge - eff)
            para_of[id(b)] = p
            prev_bottom, first_on_page = b.bbox[3], False
            open_end = b.type == PARAGRAPH and not re.search(r"[.:;!?»”\")]\s*$", text)
            last_par = p if open_end else None

        for im, tgt in deferred:                      # imagens ao lado do texto / logos lado a lado
            host = para_of.get(id(tgt))
            if host is None:
                host = word.add_paragraph()
            run = host.add_run()
            wpt = _clamp(im.bbox[2] - im.bbox[0], 12, text_w)
            run.add_picture(im.image_path, width=Pt(wpt))
            _anchor_picture(run, min(im.bbox[0], page.width - wpt - 6), im.bbox[1] - tgt.bbox[1])

        # fim da página: o original terminou antes do fim? então mantém a quebra
        if pi < len(doc.pages) - 1 and same_size(page, doc.pages[pi+1]):
            bottom = max((b.bbox[3] for b in page.blocks), default=0.0)
            signed_scan = page.source == 'scan' and any(
                b.type == IMAGE and SIGNATURE_KINDS.intersection(b.flags) for _,b in doc.all_blocks())
            if signed_scan or page.height - bottom > SHORT_PAGE * page.height or not page.blocks:
                word.add_page_break()
                last_par, prev_bottom = None, 50.0
            else:
                prev_bottom = None            # segue em fluxo contínuo

    if append_originals:
        for page in doc.pages:
            if page.image_path and os.path.exists(page.image_path):
                original_sec = word.add_section(WD_SECTION_START.NEW_PAGE)
                original_sec.orientation = WD_ORIENT.LANDSCAPE if page.width > page.height else WD_ORIENT.PORTRAIT
                original_sec.page_width, original_sec.page_height = Pt(page.width), Pt(page.height)
                original_sec.left_margin = original_sec.right_margin = Pt(50)
                original_sec.top_margin = original_sec.bottom_margin = Pt(50)
                original_sec.header.is_linked_to_previous = False
                original_sec.footer.is_linked_to_previous = False
                word.add_paragraph(f"Original - página {page.number}")
                from PIL import Image as PilImage
                with PilImage.open(page.image_path) as original:
                    iw, ih = original.size
                width = min(page.width-100, (page.height-140)*iw/ih)
                word.add_picture(page.image_path, width=Pt(width))

    word.save(out_path)
