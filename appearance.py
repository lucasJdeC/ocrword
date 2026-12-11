"""Preferências visuais locais; não modifica documentos nem o motor OCR."""
from PySide6 import QtCore, QtGui, QtWidgets as W

DEFAULT_ACCENT = '#2563eb'
MODES = [('system', 'Acompanhar o Windows'), ('light', 'Claro'), ('dark', 'Escuro')]


def foreground(color):
    """Escolhe preto ou branco pelo maior contraste com a cor escolhida."""
    rgb = QtGui.QColor(color).getRgbF()[:3]
    linear = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in rgb]
    luminance = sum(v*k for v,k in zip(linear, (.2126,.7152,.0722)))
    return '#000000' if luminance > .179 else '#ffffff'


class Appearance(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, app, settings=None):
        super().__init__(app)
        self.app = app
        self.settings = settings if settings is not None else QtCore.QSettings('OCR para Word', 'OCR para Word')
        self.mode = str(self.settings.value('appearance/mode', 'system'))
        self.accent = str(self.settings.value('appearance/accent', DEFAULT_ACCENT))
        app.styleHints().colorSchemeChanged.connect(self._system_changed)
        self.apply(self.mode, self.accent)

    def _system_changed(self, *_):
        if self.mode == 'system':
            self.apply(self.mode, self.accent)

    def apply(self, mode, accent):
        self.mode = mode if mode in dict(MODES) else 'system'
        color = QtGui.QColor(accent)
        self.accent = color.name() if color.isValid() else DEFAULT_ACCENT
        self.dark = self.mode == 'dark' or (self.mode == 'system' and
                    self.app.styleHints().colorScheme() == QtCore.Qt.ColorScheme.Dark)
        colors = ({'Window':'#20242b', 'WindowText':'#f1f5f9', 'Base':'#15191f',
                   'AlternateBase':'#292f38', 'Text':'#f1f5f9', 'Button':'#303741',
                   'ButtonText':'#f1f5f9', 'Dark':'#101318', 'Mid':'#526071',
                   'Light':'#465363', 'Midlight':'#384351', 'Shadow':'#090b0f',
                   'PlaceholderText':'#a3afbf', 'ToolTipBase':'#303741', 'ToolTipText':'#f1f5f9'}
                  if self.dark else
                  {'Window':'#f3f4f6', 'WindowText':'#17202b', 'Base':'#ffffff',
                   'AlternateBase':'#eef2f7', 'Text':'#17202b', 'Button':'#e8edf3',
                   'ButtonText':'#17202b', 'Dark':'#cbd5e1', 'Mid':'#8492a6',
                   'Light':'#ffffff', 'Midlight':'#f1f5f9', 'Shadow':'#64748b',
                   'PlaceholderText':'#64748b', 'ToolTipBase':'#ffffff', 'ToolTipText':'#17202b'})
        palette = QtGui.QPalette()
        role = QtGui.QPalette.ColorRole
        for name, value in colors.items():
            palette.setColor(getattr(role, name), QtGui.QColor(value))
        for name in ('Highlight', 'Accent'):
            palette.setColor(getattr(role, name), QtGui.QColor(self.accent))
        palette.setColor(role.HighlightedText, QtGui.QColor(foreground(self.accent)))
        palette.setColor(role.Link, QtGui.QColor('#93c5fd' if self.dark else '#1d4ed8'))
        disabled = QtGui.QPalette.ColorGroup.Disabled
        for name in ('Text', 'WindowText', 'ButtonText'):
            palette.setColor(disabled, getattr(role,name), QtGui.QColor('#8792a2' if self.dark else '#717b89'))
        self.app.setPalette(palette)
        self.changed.emit()

    def save(self):
        self.settings.setValue('appearance/mode', self.mode)
        self.settings.setValue('appearance/accent', self.accent)
        self.settings.sync()
        return self.settings.status() == QtCore.QSettings.Status.NoError


class AppearanceDialog(W.QDialog):
    def __init__(self, appearance, parent=None):
        super().__init__(parent)
        self.appearance = appearance
        self.original = (appearance.mode, appearance.accent)
        self.accent = appearance.accent
        self.setWindowTitle('Aparência')
        self.setMinimumWidth(440)
        layout = W.QVBoxLayout(self)
        form = W.QFormLayout()
        self.mode = W.QComboBox()
        for key, label in MODES:
            self.mode.addItem(label, key)
        self.mode.setCurrentIndex(self.mode.findData(appearance.mode))
        form.addRow('Tema:', self.mode)
        self.color = W.QPushButton()
        self.color.setAccessibleName('Escolher cor de destaque')
        form.addRow('Cor de destaque:', self.color)
        layout.addLayout(form)
        note = W.QLabel('As mudanças aparecem na tela para você conferir.\n'
                        'As cores dos documentos e os alertas de revisão são preservados.')
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = W.QDialogButtonBox()
        buttons.addButton('Salvar', W.QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton('Cancelar', W.QDialogButtonBox.ButtonRole.RejectRole)
        reset = buttons.addButton('Restaurar padrão', W.QDialogButtonBox.ButtonRole.ResetRole)
        layout.addWidget(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        reset.clicked.connect(self.reset_defaults)
        self.mode.currentIndexChanged.connect(self.preview)
        self.color.clicked.connect(self.choose_color)
        self.update_swatch()

    def update_swatch(self):
        self.color.setText(f'Escolher…  {self.accent.upper()}')
        self.color.setStyleSheet(f'background-color:{self.accent}; color:{foreground(self.accent)}; '
                                f'border:1px solid {self.accent}; border-radius:4px; padding:8px;')

    def preview(self, *_):
        self.appearance.apply(self.mode.currentData(), self.accent)
        self.update_swatch()

    def choose_color(self):
        color = W.QColorDialog.getColor(QtGui.QColor(self.accent), self, 'Cor de destaque',
                                       W.QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if color.isValid():
            self.accent = color.name()
            self.preview()

    def reset_defaults(self):
        self.accent = DEFAULT_ACCENT
        self.mode.setCurrentIndex(self.mode.findData('system'))
        self.preview()

    def accept(self):
        if not self.appearance.save():
            W.QMessageBox.warning(self, 'Aparência', 'Não foi possível salvar a preferência. Tente novamente.')
            return
        super().accept()

    def reject(self):
        self.appearance.apply(*self.original)
        super().reject()
