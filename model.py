"""Modelo intermediário do documento.

Tudo no projeto gira em torno dele:
    importar -> analisar -> [Document] -> revisar/editar -> gerar .docx
Coordenadas sempre em pontos (1/72 pol), origem no canto superior esquerdo.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import List, Optional, Tuple

BBox = Tuple[float, float, float, float]

# tipos de bloco
PARAGRAPH, TITLE, LIST_ITEM, IMAGE, TABLE = "paragraph", "title", "list_item", "image", "table"


@dataclass
class Line:
    text: str
    bbox: BBox
    size: float = 10.0
    bold: bool = False
    conf: float = 1.0
    colored: bool = False       # tinta colorida (carimbo, caneta)
    font: Optional[str] = None  # só em PDF digital
    segments: Optional[List[List[str]]] = None   # [[texto, "#RRGGBB" ou ""]] (cor da tinta)

    @property
    def height(self) -> float:
        return max(self.bbox[3] - self.bbox[1], 1.0)


@dataclass
class Block:
    type: str
    text: str
    bbox: BBox
    align: str = "left"          # left | center | right
    size: float = 11.0
    bold: bool = False
    conf: float = 1.0            # menor confiança entre as linhas
    flags: List[str] = field(default_factory=list)   # ex.: "cpf_invalido:123..."
    reviewed: bool = False
    image_path: Optional[str] = None
    list_kind: Optional[str] = None   # "bullet" | "number"
    rows: Optional[List[List[str]]] = None  # células da tabela (linha x coluna)
    header_bold: bool = False
    font: Optional[str] = None
    col_widths: Optional[List[float]] = None   # largura das colunas (pt)
    segments: Optional[List[List[str]]] = None   # trechos coloridos (caneta, carimbo)
    rule_below: bool = False                     # havia uma linha horizontal logo abaixo
    rule_above: bool = False                     # ... ou logo acima (linha de assinatura)
    rule_span: Optional[List[float]] = None      # [x0, x1] da linha, em pt
    original_crop_bbox: Optional[List[float]] = None
    original_crop_path: Optional[str] = None


@dataclass
class Page:
    number: int
    width: float
    height: float
    source: str                  # "digital" | "scan"
    blocks: List[Block] = field(default_factory=list)
    image_path: Optional[str] = None   # render da página original (conferência)
    image_size: Optional[List[float]] = None  # área ocupada pela imagem, em pontos


@dataclass
class Document:
    source_path: str
    pages: List[Page] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    header: List[List[str]] = field(default_factory=list)   # [[texto, alinhamento]]
    footer: List[List[str]] = field(default_factory=list)

    def all_blocks(self):
        for p in self.pages:
            for b in p.blocks:
                yield p, b

    def to_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, ensure_ascii=False, indent=2)

    @staticmethod
    def from_json(path: str) -> "Document":
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        return Document.from_dict(raw)

    @staticmethod
    def from_dict(raw: dict) -> "Document":
        pages = []
        for p in raw["pages"]:
            blocks = [Block(**{**b, "bbox": tuple(b["bbox"])}) for b in p["blocks"]]
            pages.append(Page(**{**p, "blocks": blocks}))
        return Document(raw["source_path"], pages, raw.get("warnings", []),
                        raw.get("header", []), raw.get("footer", []))
