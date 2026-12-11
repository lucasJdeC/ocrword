"""Interface de linha de comando (a GUI virá depois, usando o mesmo motor)."""
from __future__ import annotations

import argparse
import glob
import os
import sys
from typing import List

from .docx_writer import write_docx
from .importers import IMAGE_EXTS, OcrEngine, load_document
from .model import Document
from .quick_edit import apply_replacements


def _unique_path(path: str) -> str:
    """Nunca sobrescreve: acrescenta (2), (3)... se já existir."""
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(path):
        path = f"{base} ({n}){ext}"
        n += 1
    return path


def _expand(inputs: List[str]) -> List[str]:
    files = []
    for item in inputs:
        if os.path.isdir(item):
            for f in sorted(os.listdir(item)):
                if os.path.splitext(f)[1].lower() in IMAGE_EXTS | {".pdf"}:
                    files.append(os.path.join(item, f))
        else:
            files.extend(sorted(glob.glob(item)) or [item])
    return files


def _report(doc: Document) -> None:
    for page, b in doc.all_blocks():
        for f in b.flags:
            print(f"  [pág {page.number}] {f}")
        if b.conf < 0.80:
            print(f"  [pág {page.number}] baixa confiança ({b.conf:.2f}): {b.text[:60]}")
    for w in doc.warnings:
        print(f"  AVISO: {w}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ocrword", description="OCR para Word")
    ap.add_argument("inputs", nargs="+", help="arquivos, pastas ou padrões (*.pdf)")
    ap.add_argument("-o", "--out", default=".", help="pasta de saída")
    ap.add_argument("-r", "--replace", action="append", default=[],
                    metavar="ANTIGO=>NOVO", help="edição rápida (pode repetir)")
    ap.add_argument("--json", action="store_true", help="salvar também o modelo intermediário")
    ap.add_argument("--rapido", action="store_true", help="OCR em uma só passagem (mais rápido, menos exato)")
    ap.add_argument("--fonte", default="Times New Roman",
                    help="fonte padrão do Word quando o original não informa (escaneados)")
    ap.add_argument("--sem-assinaturas", action="store_true",
                    help="não inclui assinaturas, carimbos e anotações à mão no Word (contrato para reaproveitar)")
    ap.add_argument("--originals", action="store_true", help="anexar páginas originais ao Word")
    ap.add_argument("--preservar-aparencia", action="store_true",
                    help="exportar imagens das páginas originais, sem aplicar edições")
    args = ap.parse_args(argv)
    if args.preservar_aparencia and (args.replace or args.sem_assinaturas or args.originals):
        ap.error('--preservar-aparencia não combina com substituições, --sem-assinaturas ou --originals')

    mapping = {}
    for r in args.replace:
        if "=>" not in r:
            ap.error(f"--replace espera ANTIGO=>NOVO, recebeu: {r}")
        old, new = r.split("=>", 1)
        mapping[old] = new

    os.makedirs(args.out, exist_ok=True)
    ocr = OcrEngine(precise=not args.rapido)
    files = _expand(args.inputs)
    ok = fail = 0
    for f in files:
        name = os.path.splitext(os.path.basename(f))[0][:80].rstrip(" .")   # evita estourar o limite de caminho do Windows
        print(f"> {os.path.basename(f)}")
        try:
            assets = os.path.join(args.out, f".{name}_assets")
            doc = load_document(f, assets, ocr, progress=lambda m: print("   ", m))
            if mapping:
                for c in apply_replacements(doc, mapping):
                    print(f"   troca (pág {c.page}): ...{c.context}...  {c.old!r} -> {c.new!r}")
            out = _unique_path(os.path.join(args.out, f"{name}.docx"))
            if args.preservar_aparencia:
                from .visual_export import write_visual_docx
                write_visual_docx(doc,out)
            else:
                write_docx(doc, out, append_originals=args.originals, default_font=args.fonte,
                           include_signatures=not args.sem_assinaturas)
            if args.json:
                doc.to_json(_unique_path(os.path.join(args.out, f"{name}.json")))
            _report(doc)
            print(f"   salvo: {out}")
            ok += 1
        except Exception as e:          # um arquivo ruim não derruba o lote
            print(f"   ERRO: {e}")
            fail += 1
    print(f"\nConcluído: {ok} ok, {fail} com erro.")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
