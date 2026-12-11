import os
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from PySide6 import QtCore, QtGui, QtWidgets as W
from .model import IMAGE
from .review_store import save_review as store_review, load_review
from .review_edit import crop_block, restore_crop
from .visual_export import write_visual_docx


class ReviewActions:
    def _mark_dirty(self):
        self._dirty=True
        self.saved_label.setText('Alterações não salvas')

    def _options_changed(self,*_):
        if self.states:self._mark_dirty()

    def _record_edit(self,before,label,key=None):
        if self.cur.history.record(before,self.cur.doc,label,key):
            self._mark_dirty();self._history_status();self._update_status()

    def _history_status(self):
        history=self.cur.history if self.cur else None
        self.act_undo.setEnabled(bool(history and history.undo))
        self.act_redo.setEnabled(bool(history and history.redo))
        self.act_undo.setToolTip('Desfazer '+history.undo[-1][2] if history and history.undo else 'Nada para desfazer')
        self.act_redo.setToolTip('Refazer '+history.redo[-1][2] if history and history.redo else 'Nada para refazer')
        self.act_save_review.setEnabled(bool(self.states))

    def _history_step(self,backwards):
        if not self.cur:return
        source=self.cur.history.undo if backwards else self.cur.history.redo
        if not source:return
        row=self.lst.currentRow();self.cancel_crop()
        self.cur.doc=self.cur.history.step(self.cur.doc,backwards)
        self.cur.reviewed={id(b) for _,b in self.cur.doc.all_blocks() if b.reviewed}
        self._fill_blocks();self.lst.setCurrentRow(min(max(0,row),self.lst.count()-1))
        self._mark_dirty();self._history_status();self._update_status()

    def undo(self):self._history_step(True)
    def redo(self):self._history_step(False)

    def review_options(self):
        return {'visual':self.mode_visual.isChecked(),'signatures':self.chk_sign.isChecked(),
                'originals':self.chk_orig.isChecked(),'font':self.cmb_font.currentText(),
                'document':max(0,self.cmb_doc.currentIndex()),'page':max(0,self.cmb_page.currentIndex())}

    def save_review_to(self,path):
        store_review(path,[state.doc for state in self.states],self.review_options())
        self._review_path=path;self._dirty=False
        for state in self.states:state.history.merge_key=None
        self.saved_label.setText('Revisão salva às '+datetime.now().strftime('%H:%M'))
        self.statusBar().showMessage('Revisão salva: '+path)

    def save_review(self):
        if not self.states:return False
        # O diálogo permite Salvar como; o caminho anterior vem selecionado.
        default=self._review_path or str(Path.home()/'Documents'/'Minha revisão.ocrrev')
        path,_=W.QFileDialog.getSaveFileName(self,'Salvar revisão',default,'Revisão OCR (*.ocrrev)')
        if not path:return False
        if not path.lower().endswith('.ocrrev'):path+='.ocrrev'
        try:self.save_review_to(path);return True
        except Exception as error:
            W.QMessageBox.critical(self,'Erro ao salvar revisão',str(error));return False

    def _confirm_discard(self):
        if not self._dirty:return True
        choice=W.QMessageBox.question(self,'Salvar revisão?',
            'Há documentos ou alterações que ainda não foram salvos em uma revisão. Deseja salvar antes de continuar?',
            W.QMessageBox.StandardButton.Save|W.QMessageBox.StandardButton.Discard|W.QMessageBox.StandardButton.Cancel,
            W.QMessageBox.StandardButton.Save)
        if choice==W.QMessageBox.StandardButton.Cancel:return False
        return self.save_review() if choice==W.QMessageBox.StandardButton.Save else True

    def open_review(self):
        if self._thread:return
        path,_=W.QFileDialog.getOpenFileName(self,'Abrir revisão','','Revisão OCR (*.ocrrev)')
        if path and self._confirm_discard():
            try:self.open_review_from(path)
            except Exception as error:W.QMessageBox.critical(self,'Erro ao abrir revisão',str(error))

    def open_review_from(self,path):
        docs,options=load_review(path,self._assets.name)
        self.cancel_crop();self.states=[];self.cur=None
        self.cmb_doc.blockSignals(True);self.cmb_doc.clear();self.cmb_doc.blockSignals(False)
        self.doc_list.blockSignals(True);self.doc_list.clear();self.doc_list.blockSignals(False)
        for doc in docs:self.add_document(doc.source_path,doc)
        self.mode_visual.setChecked(bool(options.get('visual',False)))
        self.mode_editable.setChecked(not self.mode_visual.isChecked())
        self.chk_sign.setChecked(bool(options.get('signatures',True)))
        self.chk_orig.setChecked(bool(options.get('originals',False)))
        self.cmb_font.setCurrentText(str(options.get('font','Times New Roman')))
        self.cmb_doc.setCurrentIndex(min(max(0,int(options.get('document',0))),len(self.states)-1))
        self.cmb_page.setCurrentIndex(min(max(0,int(options.get('page',0))),len(self.cur.doc.pages)-1))
        self._review_path=path;self._dirty=False;self.saved_label.setText('Revisão restaurada')
        self.progress_text.setText('Revisão aberta. Continue a conferência.')
        self._history_status()

    def focus_review(self):
        self.steps.button(1).setChecked(True);self.right_scroll.ensureWidgetVisible(self.lst);self.lst.setFocus()

    def focus_export(self):
        self.steps.button(2).setChecked(True);self.right_scroll.ensureWidgetVisible(self.export_group)

    def _export_mode_changed(self,*_):
        visual=self.mode_visual.isChecked()
        for control in (self.chk_sign,self.chk_orig,self.cmb_font):control.setEnabled(not visual)
        self.export_note.setText('Cada página será uma imagem do original. Edições de texto, exclusões e ajustes de recorte não são aplicados neste modo.'
                                if visual else 'Texto editável com as correções e os recortes da revisão.')

    def cancel_processing(self):
        if self._thread:
            self._worker.cancel();self.btn_cancel.setEnabled(False)
            self.progress_text.setText('Cancelando após a etapa atual… Os documentos já concluídos serão mantidos.')

    def _processing_progress(self,message):
        if self._worker and not self._worker.cancelled.is_set():self.progress_text.setText(message)

    def _batch_progress(self,completed,total):
        self.progress.setRange(0,total);self.progress.setValue(completed)
        self.progress.setFormat('%v de %m arquivos')

    def _sync_sidebar(self):
        self.doc_list.blockSignals(True)
        for i,state in enumerate(self.states):
            from .gui import alerts_of
            count=sum(bool(alerts_of(b)) for _,b in state.doc.all_blocks())
            name=os.path.basename(state.path)
            display=name if len(name)<=36 else name[:33]+'…'
            text=f'{display}\n{len(state.doc.pages)} página(s) · '+(f'{count} alerta(s)' if count else 'Sem alertas')
            if i>=self.doc_list.count():self.doc_list.addItem(text)
            else:self.doc_list.item(i).setText(text)
            self.doc_list.item(i).setToolTip(state.path)
        self.doc_list.setCurrentRow(self.cmb_doc.currentIndex());self.doc_list.blockSignals(False)

    def _page_thumbnails(self):
        self.page_list.blockSignals(True);self.page_list.clear()
        if self.cur:
            self.pages_title.setText('Páginas do documento')
            for page in self.cur.doc.pages:
                item=W.QListWidgetItem(f'Página {page.number}')
                if page.image_path:
                    reader=QtGui.QImageReader(page.image_path);size=reader.size()
                    if size.isValid():reader.setScaledSize(size.scaled(85,112,QtCore.Qt.AspectRatioMode.KeepAspectRatio))
                    image=reader.read()
                    if not image.isNull():
                        pix=QtGui.QPixmap.fromImage(image);icon=QtGui.QIcon(pix)
                        icon.addPixmap(pix,QtGui.QIcon.Mode.Selected)
                        item.setIcon(icon)
                item.setSizeHint(QtCore.QSize(155,120));self.page_list.addItem(item)
            self.page_list.setCurrentRow(max(0,self.cmb_page.currentIndex()))
        self.page_list.blockSignals(False)

    def select_at(self,x,y):
        if not self.page:return
        matches=[(i,b) for i,b in enumerate(self.page.blocks) if b.bbox[0]<=x<=b.bbox[2] and b.bbox[1]<=y<=b.bbox[3]]
        if matches:
            index,_=min(matches,key=lambda pair:(pair[1].type!=IMAGE,(pair[1].bbox[2]-pair[1].bbox[0])*(pair[1].bbox[3]-pair[1].bbox[1])))
            self.lst.setCurrentRow(index)

    def current_block(self):
        row=self.lst.currentRow()
        return self.page.blocks[row] if self.page and 0<=row<len(self.page.blocks) else None

    def start_crop(self):
        block=self.current_block()
        if block and block.type==IMAGE and self.page.image_path:
            self.view.begin_crop(block.bbox);self.crop_bar.show()
            self.statusBar().showMessage('Arraste os cantos para incluir a assinatura inteira. Evite incluir legendas já editáveis.')

    def cancel_crop(self):
        self.view.end_crop();self.crop_bar.hide()

    def apply_crop(self):
        block=self.current_block()
        if not block or block.type!=IMAGE or self.view.crop is None:return
        before=deepcopy(self.cur.doc)
        try:crop_block(self.page,block,self.view.crop,self._assets.name)
        except Exception as error:W.QMessageBox.warning(self,'Recorte',str(error));return
        self._record_edit(before,'ajuste de recorte');row=self.lst.currentRow()
        self.cancel_crop();self._refresh_item(row);self._block_selected(row)

    def reset_crop(self):
        block=self.current_block()
        if not block:return
        before=deepcopy(self.cur.doc);restore_crop(block)
        self._record_edit(before,'restauração de recorte');self.view.begin_crop(block.bbox)
        self._block_selected(self.lst.currentRow());self.start_crop()
