# OCRWord — Fotos e PDF para Word

Converte fotos e PDFs em arquivos Word (.docx), com OCR local e revisão assistida. Funciona 100% offline: nada é enviado para nenhum servidor.

## O que faz

- Lê imagens (JPG, JPEG, PNG, TIFF, BMP, WebP) e PDFs
- Extrai o texto com OCR local (RapidOCR/ONNX) ou direto do PDF (PyMuPDF)
- Reconhece a estrutura do documento: títulos, parágrafos, listas e tabelas
- Gera um .docx preservando o layout, com opção de anexar as páginas originais
- Interface gráfica com original e resultado lado a lado, guiando a revisão dos trechos que precisam de conferência
- Linha de comando para processar vários arquivos de uma vez, com substituições rápidas de texto

## Como usar

```bash
pip install -r requirements.txt
```

### Interface gráfica

```bash
python -m ocrword.gui
```

Também aceita arquivos como argumento: `python -m ocrword.gui documento.pdf`.

### Linha de comando

```bash
python -m ocrword documento.pdf -o ./saida
python -m ocrword *.pdf -o ./saida --rapido
```

Opções úteis: `--json` (salva também o modelo intermediário), `--rapido` (OCR em uma só passagem), `--fonte` (fonte do documento gerado), `--sem-assinaturas`, `--originals` (anexa as páginas originais ao Word), `--preservar-aparencia` e `--replace` (substituições de texto).

## Tecnologias

- Python
- PySide6 (Qt) — interface gráfica
- RapidOCR (ONNX) — OCR local
- PyMuPDF — leitura de PDF
- python-docx — geração do Word
- Pillow, NumPy

## Status

Versão 5.2.0. Projeto pessoal.
