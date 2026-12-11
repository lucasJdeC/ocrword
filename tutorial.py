"""Tour explicativo: destaca a interface sem exigir ações ou alterar documentos."""
from PySide6 import QtCore, QtGui, QtWidgets as W
from PySide6.QtCore import Qt
from .tutorial_visuals import Spotlight, Demo

SEEN_KEY='tutorial/intro_seen'
STEPS=[
    ('Abrir documentos','act_open',
     'Use Abrir arquivos para escolher PDFs e imagens. Você também pode arrastar arquivos para a janela. '
     'É possível converter vários de uma vez; os concluídos aparecem na lista à esquerda.'),
    ('Escolher documento e página','page_list',
     'Na coluna esquerda, escolha o documento e depois a miniatura da página. '
     'A lista de documentos indica quantas páginas e quantos alertas precisam de conferência.'),
    ('Ver o original','view',
     'O painel central mostra a página original. Use + e − para ampliar ou reduzir, ou Ajustar para ver a página inteira. '
     'Ctrl com a roda do mouse também controla o zoom. Clique em um trecho para selecioná-lo na revisão.'),
    ('Revisar os trechos','lst',
     'À direita, os trechos amarelos precisam de atenção. Anterior e Próximo percorrem os alertas; F3 também avança. '
     'Selecione um texto para corrigi-lo no editor abaixo. Marcar como conferido registra sua conferência, sem validar o conteúdo automaticamente.'),
    ('Ajustar assinaturas e carimbos','view',
     'Ao selecionar uma imagem, aparece Ajustar recorte no painel direito. Arraste os cantos para incluir os traços completos e clique em Aplicar recorte. '
     'Cancelar abandona a prévia; Restaurar volta ao recorte inicial. Evite incluir legendas já reconhecidas como texto.'),
    ('Desfazer e refazer','act_undo',
     'Os botões superiores desfazem ou refazem edições, exclusões, substituições, conferências e recortes. '
     'Atalhos: Ctrl+Z e Ctrl+Y. O histórico é separado por documento e fica disponível durante a sessão.'),
    ('Salvar para continuar depois','act_save_review',
     'Salvar revisão (Ctrl+S) guarda todos os documentos abertos, imagens e correções em um arquivo .ocrrev. '
     'Use Abrir revisão para retomar, inclusive em outro computador com o programa. '
     'Não há salvamento automático. Salvar em Word não substitui salvar a revisão.'),
    ('Escolher como exportar','export_group',
     'Texto editável aplica suas correções e recortes. Preservar aparência coloca as páginas originais como imagens no Word: '
     'o texto não fica editável individualmente e as alterações da revisão não são aplicadas. '
     'Salvar em Word exporta o documento selecionado; Salvar todos exporta os documentos abertos.'),
    ('Acompanhar ou cancelar','btn_cancel',
     'O rodapé mostra o arquivo e a página em processamento, além da quantidade de arquivos concluídos. '
     'Cancelar conversão aguarda a etapa atual terminar e mantém os documentos já concluídos para revisão.'),
    ('Personalizar e consultar novamente','act_appearance',
     'Em Aparência, escolha o tema e a cor de destaque. Isso muda somente a interface. '
     'Você pode rever estas explicações a qualquer momento pelo botão Tutorial ou pela tecla F1. '
     'Antes de usar os documentos, confira especialmente nomes, números e assinaturas.'),
]


def should_offer(settings):
    return not settings.value(SEEN_KEY,False,type=bool)


def mark_seen(settings):
    settings.setValue(SEEN_KEY,True)
    settings.sync()


class WelcomeDialog(W.QDialog):
    def __init__(self,window):
        super().__init__(window)
        self.setWindowTitle('Bem-vindo ao OCR para Word')
        self.setMinimumWidth(430)
        layout=W.QVBoxLayout(self);layout.setContentsMargins(22,20,22,18);layout.setSpacing(16)
        title=W.QLabel('Quer conhecer a tela?');font=title.font();font.setPointSize(15);font.setBold(True);title.setFont(font)
        layout.addWidget(title)
        text=W.QLabel('Veja onde ficam os principais recursos e como utilizá-los.\n\n'
                      'É um passeio explicativo: não precisa abrir arquivos nem realizar tarefas. '
                      'Você pode sair a qualquer momento e rever pelo botão Tutorial.')
        text.setWordWrap(True);layout.addWidget(text)
        buttons=W.QDialogButtonBox()
        self.start=buttons.addButton('Ver tutorial',W.QDialogButtonBox.ButtonRole.AcceptRole)
        self.skip=buttons.addButton('Pular agora',W.QDialogButtonBox.ButtonRole.RejectRole)
        self.start.setDefault(True);layout.addWidget(buttons)
        buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject)


class TutorialDialog(W.QDialog):
    def __init__(self,window):
        super().__init__(window)
        self.window=window;self.index=0;self.old_scroll=window.right_scroll.verticalScrollBar().value()
        self.setWindowTitle('Tutorial · OCR para Word')
        self.setMinimumWidth(500);self.resize(540,470)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.band=Spotlight(window)
        self.timer=QtCore.QTimer(self);self.timer.setSingleShot(True);self.timer.timeout.connect(self.position_step)
        self.band.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout=W.QVBoxLayout(self);layout.setContentsMargins(22,18,22,18);layout.setSpacing(12)
        self.counter=W.QLabel();layout.addWidget(self.counter)
        self.heading=W.QLabel();self.heading.setWordWrap(True)
        font=self.heading.font();font.setPointSize(15);font.setBold(True);self.heading.setFont(font);layout.addWidget(self.heading)
        self.body=W.QLabel();self.body.setWordWrap(True);self.body.setTextFormat(Qt.TextFormat.PlainText)
        self.body.setAlignment(Qt.AlignmentFlag.AlignTop|Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.body,1)
        demo_header=W.QHBoxLayout()
        demo_header.addWidget(W.QLabel('Demonstração ilustrativa · dados fictícios'),1)
        self.pause_button=W.QPushButton('Pausar');self.pause_button.setCheckable(True)
        demo_header.addWidget(self.pause_button);layout.addLayout(demo_header)
        self.demo=Demo(self);layout.addWidget(self.demo)
        self.pause_button.toggled.connect(self.pause_demo)
        hint=W.QLabel('Siga a seta amarela na tela para localizar o controle real.');hint.setWordWrap(True);layout.addWidget(hint)
        row=W.QHBoxLayout();self.exit_button=W.QPushButton('Sair do tutorial')
        self.previous=W.QPushButton('Anterior');self.next=W.QPushButton('Próximo')
        row.addWidget(self.exit_button);row.addStretch();row.addWidget(self.previous);row.addWidget(self.next);layout.addLayout(row)
        self.exit_button.clicked.connect(self.reject);self.previous.clicked.connect(self.back);self.next.clicked.connect(self.advance)
        self.finished.connect(self.cleanup)
        self.render_step()

    def render_step(self):
        title,target,text=STEPS[self.index]
        self.counter.setText(f'{self.index+1} de {len(STEPS)} · Guia da interface')
        self.heading.setText(title);self.body.setText(text)
        self.demo.set_step(self.index)
        self.previous.setEnabled(self.index>0)
        self.next.setText('Concluir' if self.index==len(STEPS)-1 else 'Próximo')
        widget=getattr(self.window,target)
        if isinstance(widget,QtGui.QAction):widget=self.window.main_toolbar.widgetForAction(widget)
        if self.window.right_scroll.isAncestorOf(widget):
            self.window.right_scroll.ensureWidgetVisible(widget,20,20)
        self.target=widget
        self.timer.start(0)

    def position_step(self):
        if not self.isVisible() or not self.target:return
        window=self.window;widget=self.target
        rect=QtCore.QRect(widget.mapTo(window,QtCore.QPoint()),widget.size()).intersected(window.rect())
        if window.right_scroll.isAncestorOf(widget):
            viewport=window.right_scroll.viewport()
            rect=rect.intersected(QtCore.QRect(viewport.mapTo(window,QtCore.QPoint()),viewport.size()))
        self.band.point_to(rect,self.index+1)
        # Coloca a explicação do lado oposto à área destacada.
        global_window=QtCore.QRect(window.mapToGlobal(QtCore.QPoint()),window.size())
        left=rect.center().x()>window.width()/2
        x=global_window.left()+26 if left else global_window.right()-self.width()-26
        y=global_window.top()+max(120,(window.height()-self.height())//2)
        screen=window.screen().availableGeometry()
        x=max(screen.left()+8,min(x,screen.right()-self.width()-8))
        y=max(screen.top()+8,min(y,screen.bottom()-self.height()-8))
        self.move(x,y)

    def showEvent(self,event):
        super().showEvent(event);self.timer.start(0)

    def advance(self):
        if self.index==len(STEPS)-1:self.accept()
        else:self.index+=1;self.render_step()

    def back(self):
        if self.index:self.index-=1;self.render_step()

    def pause_demo(self,paused):
        self.demo.pause(paused)
        self.pause_button.setText('Continuar animação' if paused else 'Pausar')

    def cleanup(self,*_):
        self.timer.stop()
        self.demo.timer.stop()
        self.band.hide();self.band.deleteLater()
        self.window.right_scroll.verticalScrollBar().setValue(self.old_scroll)


def open_tutorial(window):
    current=getattr(window,'_tutorial',None)
    if current and current.isVisible():current.raise_();current.activateWindow();return current
    dialog=TutorialDialog(window);window._tutorial=dialog
    dialog.finished.connect(lambda *_:setattr(window,'_tutorial',None))
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.open()
    return dialog


def offer_tutorial(window):
    settings=window.appearance.settings
    if not should_offer(settings):return None
    dialog=WelcomeDialog(window);window._welcome=dialog
    def finished(result):
        mark_seen(settings)
        window._welcome=None
        if result==W.QDialog.DialogCode.Accepted:open_tutorial(window)
    dialog.finished.connect(finished)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.open()
    return dialog
