"""Tela do OCR para Word: converte, mostra original e resultado lado a lado e
guia o funcionário pelos trechos que precisam de conferência.

Usa exatamente o mesmo motor da linha de comando.
"""
from __future__ import annotations

import os
import sys
import tempfile
import shutil
from copy import deepcopy
from threading import Event
from dataclasses import dataclass, field
from typing import List, Optional, Set

from PySide6 import QtCore, QtGui, QtWidgets as W
from PySide6.QtCore import Qt

from . import validators
from .appearance import Appearance, AppearanceDialog, foreground
from .docx_writer import write_docx
from .importers import IMAGE_EXTS, OcrEngine, ConversionCancelled, load_document
from .model import Block, Document, IMAGE, LIST_ITEM, PARAGRAPH, TABLE, TITLE
from .quick_edit import apply_replacements
from .review_edit import History
from .review_actions import ReviewActions
from .page_view import PageView
from .visual_export import write_visual_docx

LOW_CONF = 0.80
TYPE_NAMES = {PARAGRAPH: "Parágrafo", TITLE: "Título", LIST_ITEM: "Item de lista",
              TABLE: "Tabela", IMAGE: "Imagem"}
EDITABLE_TYPES = [PARAGRAPH, TITLE, LIST_ITEM]
ALERT_BG = QtGui.QColor(255, 240, 150)
DONE_BG = QtGui.QColor(212, 238, 212)

FLAG_TEXT = {
    "cpf_invalido": "CPF inválido", "cnpj_invalido": "CNPJ inválido",
    "data_invalido": "Data inválida", "hora_invalido": "Horário suspeito",
    "valor": "Conferir valor", "palavra_colada_suspeita": "Possível palavra colada (faltou espaço)",
    "nome_divergente": "Nome parecido com outro trecho: conferir",
    "texto_colorido": "Texto colorido (carimbo ou caneta?)",
    "marcador_inferido": "Marcador de lista deduzido: confira",
    "assinatura_provavel": "Assinatura/rubrica mantida como imagem: confira posição e se não cobre texto",
    "carimbo_ou_selo": "Carimbo/selo mantido como imagem: confira posição",
    "anotacao_manuscrita": "Anotação à mão mantida como imagem (não é texto)",
}


def alerts_of(b: Block) -> List[str]:
    out = []
    if b.reviewed:
        return out
    if b.type == IMAGE:
        for f in b.flags:
            if f in FLAG_TEXT:
                out.append(FLAG_TEXT[f])
        return out
    if b.conf < LOW_CONF:
        out.append(f"Baixa confiança do OCR ({b.conf:.0%})")
    for f in b.flags:
        kind, _, val = f.partition(":")
        if kind in FLAG_TEXT:
            out.append(f"{FLAG_TEXT[kind]}: {val}" if val else FLAG_TEXT[kind])
    return out


@dataclass
class DocState:
    path: str
    doc: Document
    history: History = field(default_factory=History)
    reviewed: Set[int] = field(default_factory=set)      # id(bloco)


# ---------------------------------------------------------------- processamento em segundo plano
class Worker(QtCore.QObject):
    progress = QtCore.Signal(str)
    done = QtCore.Signal(str, object)
    failed = QtCore.Signal(str, str)
    finished = QtCore.Signal()
    batch = QtCore.Signal(int, int)

    def __init__(self, files: List[str], precise: bool, assets_root: str):
        super().__init__()
        self.files, self.precise = files, precise
        self.assets_root = assets_root
        self.cancelled = Event()

    def cancel(self):
        self.cancelled.set()

    def check_cancel(self):
        if self.cancelled.is_set():
            raise ConversionCancelled()

    def report(self, name, message):
        self.check_cancel()
        self.progress.emit(f"{name}: {message}")

    @QtCore.Slot()
    def run(self):
        try:
            engine = OcrEngine(precise=self.precise, check_cancel=self.check_cancel)
            for index, f in enumerate(self.files):
                self.batch.emit(index,len(self.files))
                assets = None
                try:
                    self.check_cancel()
                    self.report(os.path.basename(f),f"Arquivo {index+1}/{len(self.files)}")
                    assets = tempfile.mkdtemp(prefix="documento_", dir=self.assets_root)
                    doc = load_document(f, assets, engine,
                                        progress=lambda m, n=os.path.basename(f): self.report(n, m))
                    self.check_cancel()
                    self.done.emit(f, doc)
                    assets = None  # mantido até fechar a sessão: prévia e exportação usam estes arquivos
                except ConversionCancelled:
                    break
                except Exception as e:
                    self.failed.emit(f, str(e))
                finally:
                    if assets is not None:
                        shutil.rmtree(assets, ignore_errors=True)
                self.batch.emit(index+1,len(self.files))
        except Exception as e:
            self.failed.emit("", str(e))
        finally:
            self.finished.emit()


# ---------------------------------------------------------------- janela principal
class MainWindow(ReviewActions, W.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("OCR para Word")
        self.setAcceptDrops(True)
        self.states: List[DocState] = []
        self.cur: Optional[DocState] = None
        self._loading = False
        self._dirty = False
        self._review_path = None
        self._closing = False
        self._assets = tempfile.TemporaryDirectory(prefix="ocrword_sessao_")
        self._thread: Optional[QtCore.QThread] = None

        app = W.QApplication.instance()
        if not hasattr(app, '_appearance'):
            app._appearance = Appearance(app)
        self.appearance = app._appearance
        self._build_ui()
        self.appearance.changed.connect(self._apply_appearance)
        self._apply_appearance()
        self.statusBar().showMessage("Abra ou arraste PDFs e imagens para começar.")

    def _apply_appearance(self):
        dark = self.appearance.dark
        for button in self.steps.buttons():
            button.setStyleSheet('QPushButton {padding:6px 14px;} QPushButton:checked {'
                f'background:{self.appearance.accent}; color:{foreground(self.appearance.accent)}; '
                f'border:1px solid {self.appearance.accent}; border-radius:3px;}}')
        self.lbl_alert.setStyleSheet('color:' + ('#ffcf70' if dark else '#805000') + ';')
        self.view.label.setStyleSheet('color:' + ('#cbd5e1' if dark else '#17202b') + ';')
        self.btn_export.setStyleSheet(
            f'font-weight:bold; padding:6px 14px; background-color:{self.appearance.accent}; '
            f'color:{foreground(self.appearance.accent)}; '
            f'border:1px solid {self.appearance.accent}; border-radius:4px;')

    def show_appearance(self):
        AppearanceDialog(self.appearance, self).exec()

    def show_tutorial(self):
        from .tutorial import open_tutorial
        open_tutorial(self)

    def offer_tutorial(self):
        from .tutorial import offer_tutorial
        offer_tutorial(self)

    # ---------- interface
    def _build_ui(self):
        from .ui_layout import build
        build(self)

    def showEvent(self, e):
        super().showEvent(e)
        if not self._sized:                              # original à esquerda ocupa ~58%
            self._sized = True
            self.split.setSizes([190, int(self.width() * 0.46), int(self.width() * 0.38)])
            self.view.render()

    def _set_enabled(self, on: bool):
        for w in (self.btn_next, self.btn_prev, self.btn_ok, self.btn_del, self.btn_rep,
                  self.btn_export, self.btn_export_all, self.editor, self.cmb_type):
            w.setEnabled(on)

    def _fit(self):
        self.view.zoom = None
        self.view.render()

    # ---------- abrir / processar
    def open_files(self):
        exts = " ".join(f"*{e}" for e in sorted(IMAGE_EXTS | {".pdf"}))
        files, _ = W.QFileDialog.getOpenFileNames(self, "Escolha os documentos", "",
                                                  f"Documentos ({exts})")
        if files:
            self.start_processing(files)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        files = [f for f in files if os.path.splitext(f)[1].lower() in IMAGE_EXTS | {".pdf"}]
        if files:
            self.start_processing(files)

    def start_processing(self, files: List[str]):
        if self._thread:
            return
        self.act_open.setEnabled(False)
        self.progress.setRange(0, len(files))
        self.progress.setValue(0)
        self.btn_cancel.setEnabled(True)
        self.act_open_review.setEnabled(False)
        self.progress_text.setText("Iniciando conversão…")
        self._thread = QtCore.QThread()
        self._worker = Worker(files, precise=not self.chk_fast.isChecked(), assets_root=self._assets.name)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._processing_progress)
        self._worker.batch.connect(self._batch_progress)
        self._worker.done.connect(self.add_document)
        self._worker.failed.connect(self._failed)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.finished.connect(self._finished)
        self._thread.start()

    def _failed(self, path, msg):
        if self._closing:
            return
        W.QMessageBox.warning(self, "Não foi possível converter",
                              f"{os.path.basename(path)}\n\n{msg}")

    def _finished(self):
        cancelled = self._worker.cancelled.is_set()
        self._thread.quit()
        self._thread.wait()
        self._thread.deleteLater()
        self._thread = None
        self._worker = None
        self.btn_cancel.setEnabled(False)
        self.act_open_review.setEnabled(True)
        self.progress_text.setText("Conversão cancelada. Resultados concluídos foram mantidos." if cancelled else "Processamento concluído.")
        self.act_open.setEnabled(True)
        if self._closing:
            self.close()
            return
        self._update_status()

    def add_document(self, path: str, doc: Document):
        if self._closing:
            return
        st = DocState(path, doc)
        st.reviewed = {id(b) for _, b in doc.all_blocks() if b.reviewed}
        self.states.append(st)
        self.cmb_doc.blockSignals(True)
        self.cmb_doc.addItem(os.path.basename(path))
        self.cmb_doc.blockSignals(False)
        if self.cur is None or len(self.states) == 1:
            self.cmb_doc.setCurrentIndex(len(self.states) - 1)
            self._doc_changed(len(self.states) - 1)
            self.goto_alert(+1, quiet=True)
        self._set_enabled(True)
        if not self._thread:
            self.progress_text.setText('Documento disponível para revisão.')
        self.steps.button(1).setChecked(True)
        self._mark_dirty()
        self._sync_sidebar()
        self._history_status()

    # ---------- navegação
    def _doc_changed(self, idx: int):
        if idx < 0 or idx >= len(self.states):
            return
        self.cancel_crop()
        self.cur = self.states[idx]
        self.cur.history.merge_key = None
        self.cmb_page.blockSignals(True)
        self.cmb_page.clear()
        for p in self.cur.doc.pages:
            self.cmb_page.addItem(str(p.number))
        self.cmb_page.blockSignals(False)
        self._page_thumbnails()
        self._fill_blocks()
        self._history_status()
        self._update_status()

    @property
    def page(self):
        if not self.cur or not self.cur.doc.pages:
            return None
        return self.cur.doc.pages[max(0, self.cmb_page.currentIndex())]

    def _fill_blocks(self, *_):
        self.cancel_crop()
        self.page_list.blockSignals(True)
        self.page_list.setCurrentRow(self.cmb_page.currentIndex())
        self.page_list.blockSignals(False)
        page = self.page
        self.lst.blockSignals(True)
        self.lst.clear()
        if page:
            for b in page.blocks:
                self.lst.addItem(self._item_for(b))
        self.lst.blockSignals(False)
        self._refresh_view()
        self._block_selected(-1)

    def _item_for(self, b: Block) -> W.QListWidgetItem:
        snippet = (b.text or "").replace("\n", " ↵ ")
        snippet = snippet if len(snippet) <= 110 else snippet[:107] + "…"
        it = W.QListWidgetItem(f"{TYPE_NAMES.get(b.type, b.type)} · {snippet}" if b.type != IMAGE
                               else "Imagem (logotipo, carimbo ou assinatura)")
        al = alerts_of(b)
        if al:
            it.setBackground(ALERT_BG)
            it.setForeground(QtGui.QColor("#302400"))
            it.setToolTip("\n".join(al))
        elif b.reviewed:
            it.setBackground(DONE_BG)
            it.setForeground(QtGui.QColor("#173b20"))
        return it

    def _refresh_item(self, row: int):
        page = self.page
        if page and 0 <= row < len(page.blocks):
            new = self._item_for(page.blocks[row])
            self.lst.blockSignals(True)
            old = self.lst.item(row)
            old.setText(new.text())
            old.setBackground(new.background())
            old.setForeground(new.foreground())
            old.setToolTip(new.toolTip())
            self.lst.blockSignals(False)

    def _refresh_view(self):
        page = self.page
        if not page:
            self.view.show_page(None, 1, [], None)
            return
        row = self.lst.currentRow()
        sel = page.blocks[row].bbox if 0 <= row < len(page.blocks) else None
        self.view.show_page(page.image_path, page.width,
                            [b.bbox for b in page.blocks if alerts_of(b)], sel, page.height, page.image_size)
        self.view.reveal()

    def _block_selected(self, row: int):
        self.cancel_crop()
        if self.cur: self.cur.history.merge_key = None
        page = self.page
        self._loading = True
        try:
            b = page.blocks[row] if page and 0 <= row < len(page.blocks) else None
            self.editor.setPlainText("" if not b else (b.text or ""))
            is_img = b is None or b.type == IMAGE
            self.editor.setVisible(not is_img)
            self.editor.setEnabled(not is_img)
            self.image_preview.setVisible(b is not None and b.type == IMAGE)
            self.image_preview.clear()
            self.btn_crop.setVisible(b is not None and b.type == IMAGE)
            self.btn_crop.setEnabled(bool(b and b.type == IMAGE and page.image_path))
            self.cmb_type.setVisible(not is_img)
            self.btn_ok.setEnabled(b is not None);self.btn_del.setEnabled(b is not None)
            if b and b.type == IMAGE and b.image_path:
                pix = QtGui.QPixmap(b.image_path)
                self.image_preview.setPixmap(pix.scaled(max(100,self.right_scroll.width()-70),96,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
            self.cmb_type.setEnabled(b is not None and b.type in EDITABLE_TYPES)
            if b is not None and b.type in EDITABLE_TYPES:
                self.cmb_type.setCurrentIndex(EDITABLE_TYPES.index(b.type))
            self.lbl_alert.setText("\n".join("⚠ " + a for a in alerts_of(b)) if b else "")
        finally:
            self._loading = False
        self.view.set_marks([b.bbox for b in page.blocks if alerts_of(b)] if page else [],
                            page.blocks[row].bbox if page and 0 <= row < len(page.blocks) else None)
        self.view.reveal()

    def _all_alerts(self):
        out = []
        if self.cur:
            for pi, p in enumerate(self.cur.doc.pages):
                for bi, b in enumerate(p.blocks):
                    if alerts_of(b):
                        out.append((pi, bi))
        return out

    def goto_alert(self, step: int, quiet: bool = False):
        alerts = self._all_alerts()
        if not alerts:
            if not quiet:
                self.statusBar().showMessage("Nenhum alerta pendente. Confira o texto e salve em Word.")
            return
        here = (max(0, self.cmb_page.currentIndex()), self.lst.currentRow())
        if step > 0:
            nxt = next((a for a in alerts if a > here), alerts[0])
        else:
            nxt = next((a for a in reversed(alerts) if a < here), alerts[-1])
        if nxt[0] != self.cmb_page.currentIndex():
            self.cmb_page.setCurrentIndex(nxt[0])
        self.lst.setCurrentRow(nxt[1])

    # ---------- edição
    def _text_edited(self):
        if self._loading or not self.page:
            return
        row = self.lst.currentRow()
        if not (0 <= row < len(self.page.blocks)):
            return
        b = self.page.blocks[row]
        if b.type == IMAGE:
            return
        text = self.editor.toPlainText()
        if text == b.text: return
        before = deepcopy(self.cur.doc)
        b.text = text
        b.reviewed = False
        if b.type == TABLE:
            b.rows = [[c.strip() for c in ln.split("|")] for ln in text.split("\n") if ln.strip()]
        b.flags = validators.flags_para(text)           # recalcula CPF/CNPJ/datas/horas
        b.conf = 1.0                                    # quem editou, conferiu
        self.cur.reviewed.discard(id(b))
        b.segments = None
        self._record_edit(before, "edição de texto", (self.cmb_page.currentIndex(), row))
        self._refresh_item(row)
        self.lbl_alert.setText("\n".join("⚠ " + a for a in alerts_of(b)))
        self._update_status()

    def _type_changed(self, _):
        page, row = self.page, self.lst.currentRow()
        if not page or not (0 <= row < len(page.blocks)):
            return
        b = page.blocks[row]
        before = deepcopy(self.cur.doc)
        b.type = self.cmb_type.currentData()
        if b.type == LIST_ITEM and not b.list_kind:
            b.list_kind = "number" if b.text[:1].isdigit() else "bullet"
        elif b.type != LIST_ITEM:
            b.list_kind = None
        if b.type == TITLE:
            b.bold = True
        self._record_edit(before,"tipo do trecho")
        self._refresh_item(row)

    def mark_reviewed(self):
        page, row = self.page, self.lst.currentRow()
        if not page or not (0 <= row < len(page.blocks)):
            return
        b = page.blocks[row]
        before = deepcopy(self.cur.doc)
        b.conf = 1.0
        b.reviewed = True                             # classificação preservada
        self.cur.reviewed.add(id(b))
        self._record_edit(before,"conferência de trecho")
        self._refresh_item(row)
        self._update_status()
        self.goto_alert(+1, quiet=True)
        self._refresh_view()

    def delete_block(self):
        page, row = self.page, self.lst.currentRow()
        if not page or not (0 <= row < len(page.blocks)):
            return
        before = deepcopy(self.cur.doc)
        del page.blocks[row]
        self._record_edit(before,"exclusão de trecho")
        self._fill_blocks()
        self.lst.setCurrentRow(min(row, self.lst.count() - 1))
        self._update_status()

    def replace_all(self):
        old, new = self.ed_old.text(), self.ed_new.text()
        if not self.cur or not old:
            return
        before = deepcopy(self.cur.doc)
        changes = apply_replacements(self.cur.doc, {old: new})
        self._record_edit(before,"substituição de texto")
        self._fill_blocks()
        self._update_status()
        self.statusBar().showMessage(
            f"{len(changes)} troca(s) feita(s). Valores por extenso e outros trechos relacionados "
            "não mudam sozinhos: confira." if changes else "Texto não encontrado.")

    # ---------- exportação
    def export_docx(self):
        if not self.cur:
            return
        default = os.path.splitext(os.path.basename(self.cur.path))[0][:80].rstrip(" .") + ".docx"
        folder = os.path.dirname(self.cur.path)
        path, _ = W.QFileDialog.getSaveFileName(self, "Salvar em Word",
                                                os.path.join(folder, default), "Word (*.docx)")
        if not path:
            return
        pending = 0 if self.mode_visual.isChecked() else len(self._all_alerts())
        if pending:
            r = W.QMessageBox.question(
                self, "Ainda há alertas",
                f"Existem {pending} trecho(s) sem conferir (destacados em amarelo no Word).\n"
                "Salvar mesmo assim?")
            if r != W.QMessageBox.StandardButton.Yes:
                return
        try:
            self._write(self.cur, path)
        except Exception as e:
            W.QMessageBox.critical(self, "Erro ao salvar", str(e))
            return
        self.statusBar().showMessage(f"Salvo: {path}")
        self._open_in_word(path)

    def _open_in_word(self, path: str):
        if self.chk_open.isChecked() and sys.platform == "win32":
            try:
                os.startfile(path)                      # abre no Word (Windows)
            except Exception:
                pass

    def _write(self, st: "DocState", path: str):
        if self.mode_visual.isChecked():
            write_visual_docx(st.doc,path)
            return
        write_docx(st.doc, path, append_originals=self.chk_orig.isChecked(),
                   include_signatures=self.chk_sign.isChecked(),
                   default_font=self.cmb_font.currentText().strip() or "Times New Roman")

    def export_all(self):
        """Salva todos os documentos abertos numa pasta; nunca sobrescreve (acrescenta (2), (3)...)."""
        if not self.states:
            return
        pending = sum(len([1 for p in st.doc.pages for b in p.blocks if alerts_of(b)]) for st in self.states)
        if not self.mode_visual.isChecked() and pending and W.QMessageBox.question(
                self, "Ainda há alertas",
                f"Existem {pending} trecho(s) sem conferir nos documentos abertos.\nSalvar todos mesmo assim?"
        ) != W.QMessageBox.StandardButton.Yes:
            return
        folder = W.QFileDialog.getExistingDirectory(self, "Pasta para salvar os documentos",
                                                    os.path.dirname(self.states[0].path))
        if not folder:
            return
        saved, failed = [], []
        for st in self.states:
            base = os.path.splitext(os.path.basename(st.path))[0][:80].rstrip(" .")
            out, n = os.path.join(folder, base + ".docx"), 2
            while os.path.exists(out):
                out, n = os.path.join(folder, f"{base} ({n}).docx"), n + 1
            try:
                self._write(st, out)
                saved.append(out)
            except Exception as e:
                failed.append(f"{base}: {e}")
        msg = f"{len(saved)} documento(s) salvo(s) em {folder}"
        if failed:
            msg += f"\n\nCom erro:\n" + "\n".join(failed)
        self.statusBar().showMessage(msg.split("\n")[0])
        W.QMessageBox.information(self, "Salvar todos", msg)
        if saved and sys.platform == "win32":
            try:
                os.startfile(folder)
            except Exception:
                pass

    def _update_status(self):
        if not self.cur:
            return
        n = len(self._all_alerts())
        self.alert_count.setText(f"{n} trecho(s) para conferir" if n else "Sem alertas pendentes")
        self._sync_sidebar()
        msg = f"{os.path.basename(self.cur.path)} — " + (
            f"{n} trecho(s) para conferir (F3 vai ao próximo)" if n else "tudo conferido")
        for w in self.cur.doc.warnings:
            msg += f"  |  {w}"
        self.statusBar().showMessage(msg)

    def closeEvent(self, e):
        if self._thread:
            self._closing = True
            self._worker.cancel()
            self.setEnabled(False)
            self.statusBar().showMessage("Encerrando com segurança… aguardando a etapa atual terminar.")
            e.ignore()
            return
        if not self._confirm_discard():
            self._closing = False
            self.setEnabled(True)
            e.ignore()
            return
        # Só remove nossos temporários depois que o processamento terminou.
        try:
            self._assets.cleanup()
        except OSError as error:
            W.QMessageBox.warning(self, "Arquivos temporários",
                                  f"Não foi possível remover todos os temporários desta sessão: {error}")
        super().closeEvent(e)


def main(argv=None) -> int:
    app = W.QApplication(argv or sys.argv)
    app.setStyle("Fusion")
    win = MainWindow()
    screen=app.primaryScreen().availableGeometry()
    win.resize(min(1480,screen.width()-40),min(950,screen.height()-70))
    win.show()
    files = [a for a in sys.argv[1:] if os.path.exists(a)]
    if len(files)==1 and files[0].lower().endswith(".ocrrev"):
        try: win.open_review_from(files[0])
        except Exception as error: W.QMessageBox.critical(win,"Erro ao abrir revisão",str(error))
    elif files:
        win.start_processing(files)
    QtCore.QTimer.singleShot(0,win.offer_tutorial)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
