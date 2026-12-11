"""Exporta o original como páginas de imagem, sem reconstrução de texto."""
from pathlib import Path
from docx import Document
from docx.shared import Pt
from docx.enum.section import WD_SECTION_START, WD_ORIENT
from docx.enum.text import WD_LINE_SPACING
from PIL import Image


def write_visual_docx(doc, path):
    if not doc.pages:
        raise ValueError('Documento sem páginas.')
    word=Document()
    for index,page in enumerate(doc.pages):
        if not page.image_path or not Path(page.image_path).is_file():
            raise ValueError(f'Imagem original da página {page.number} indisponível.')
        section=word.sections[0] if index==0 else word.add_section(WD_SECTION_START.NEW_PAGE)
        section.orientation=WD_ORIENT.LANDSCAPE if page.width>page.height else WD_ORIENT.PORTRAIT
        section.page_width,section.page_height=Pt(page.width),Pt(page.height)
        section.top_margin=section.bottom_margin=Pt(0)
        section.left_margin=section.right_margin=Pt(0)
        section.header_distance=section.footer_distance=Pt(0)
        # O parágrafo de quebra de seção não deve criar uma página vazia extra.
        if index:
            boundary=word.paragraphs[-1]
            boundary.paragraph_format.space_before=Pt(0)
            boundary.paragraph_format.space_after=Pt(0)
            boundary.paragraph_format.line_spacing_rule=WD_LINE_SPACING.EXACTLY
            boundary.paragraph_format.line_spacing=Pt(1)
            boundary.paragraph_format.keep_with_next=False
        paragraph=word.add_paragraph()
        fmt=paragraph.paragraph_format
        fmt.space_before=fmt.space_after=Pt(0)
        fmt.keep_with_next=False
        with Image.open(page.image_path) as image:
            width,height=image.size
        factor=min(page.width/width,(page.height-3)/height)
        paragraph.add_run().add_picture(page.image_path,width=Pt(width*factor),height=Pt(height*factor))
    word.save(path)
