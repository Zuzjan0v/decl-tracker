"""Оформление в стиле торгового терминала: плотные таблицы, один янтарный акцент, зелёный/красный — только для покупок и продаж."""
from PySide6.QtGui import QColor, QFont, QPalette

# Палитра «терминал»: глубокий сине-графитовый фон, один янтарный акцент, зелёный = покупка, красный = продажа.
BG = "#0b0f17"        # фон окна
SIDE = "#080b11"      # боковое меню
CARD = "#111722"      # карточки
CARD2 = "#172030"     # поля и вложенные блоки
LINE = "#212a3a"      # границы
LINE_HI = "#33415a"   # граница при наведении
TEXT = "#e7ebf3"
MUTED = "#9aa5b8"     # контраст к фону ≈ 7.5:1
FAINT = "#7a869c"     # контраст к фону ≈ 5:1 (не ниже AA)
ACCENT = "#f5a524"    # янтарный — главные действия и фокус
ACCENT_HI = "#ffbb45"
ON_ACCENT = "#17120a"  # текст на янтарном
GOOD = "#2ecc71"      # покупка / рост
GOOD_BG = "#0f2a1c"
BAD = "#ff6b6b"       # продажа / падение / ошибка
BAD_BG = "#2e1517"
WARN = "#fb923c"      # предупреждение (оранжевый, не путать с акцентом)
WARN_BG = "#2e1c0e"
INFO = "#7cb4ff"
SEL = "#2a2416"       # выделенная строка таблицы (тёплый, под акцент)
MONO = "Cascadia Mono, Consolas, monospace"
FONT = ["Segoe UI Variable Text", "Segoe UI"]

QSS = f"""
* {{ outline: none; }}
QWidget {{ color: {TEXT}; font-size: 10pt; }}
QMainWindow, QDialog, QStackedWidget#pages, QWidget#page {{ background: {BG}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}

/* ---------- боковое меню ---------- */
QFrame#sidebar {{ background: {SIDE}; border-right: 1px solid {LINE}; }}
QLabel#brand {{ font-size: 11.5pt; font-weight: 700; padding: 0; }}
QLabel#brandSub {{ color: {MUTED}; font-size: 9pt; padding: 0 6px 8px 6px; }}
QLabel#logo {{ background: {ACCENT}; border-radius: 9px; }}
QLabel#brandSub {{ color: {FAINT}; font-size: 8.5pt; padding: 0; }}
QPushButton#nav {{ text-align: left; padding: 9px 12px; border: none; border-radius: 8px;
                   color: {MUTED}; font-size: 10pt; background: transparent; }}
QPushButton#nav:hover {{ background: {CARD}; color: {TEXT}; }}
QPushButton#nav:checked {{ background: {CARD2}; color: {TEXT}; font-weight: 600; }}
QPushButton#nav:focus {{ background: {CARD}; color: {TEXT}; }}
QLabel#chip {{ color: {MUTED}; font-size: 8.5pt; padding: 1px 8px; }}

/* ---------- заголовки и тексты ---------- */
QLabel#h1 {{ font-size: 18pt; font-weight: 700; letter-spacing: -0.3px; }}
QLabel#sub {{ color: {MUTED}; font-size: 10pt; }}
QLabel#section {{ font-size: 10.5pt; font-weight: 600; }}
QLabel#eyebrow {{ color: {ACCENT}; font-size: 8pt; font-weight: 700; letter-spacing: 1.2px; }}
QLabel#hint {{ color: {MUTED}; }}
QLabel#faint {{ color: {FAINT}; font-size: 9pt; }}
QLabel#empty {{ color: {MUTED}; font-size: 10.5pt; }}
QLabel#mono {{ font-family: {MONO}; font-size: 11.5pt; }}
QLabel#bigAddr {{ font-family: {MONO}; font-size: 11.5pt; font-weight: 600; }}
QLabel#statValue {{ font-size: 16pt; font-weight: 700; }}
QLabel#statLabel {{ color: {FAINT}; font-size: 8.5pt; font-weight: 600; letter-spacing: 0.3px; }}
QLabel#badgeGood {{ background: {GOOD_BG}; color: {GOOD}; border-radius: 10px; padding: 3px 10px; font-weight: 600; }}
QLabel#badgeWarn {{ background: {WARN_BG}; color: {WARN}; border-radius: 10px; padding: 3px 10px; font-weight: 600; }}
QLabel#badgeBad {{ background: {BAD_BG}; color: {BAD}; border-radius: 10px; padding: 3px 10px; font-weight: 600; }}
QLabel#badgeInfo {{ background: {CARD2}; color: {MUTED}; border-radius: 10px; padding: 3px 10px; font-weight: 600; }}
QLabel#error {{ color: {BAD}; }}
QLabel#ok {{ color: {GOOD}; }}

/* ---------- карточки ---------- */
QFrame#card {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 10px; }}
QFrame#summary {{ background: {CARD}; border: 1px solid {LINE}; border-left: 3px solid {ACCENT}; border-radius: 10px; }}
QLabel#summaryHead {{ color: {ACCENT}; font-size: 8pt; font-weight: 700; letter-spacing: 1.2px; }}
QLabel#summaryLine {{ color: {TEXT}; font-size: 10.5pt; }}
QPushButton#fold {{ background: transparent; border: none; color: {MUTED}; font-weight: 600; padding: 4px 0; text-align: left; }}
QPushButton#fold:hover {{ color: {TEXT}; }}
QPushButton#fold:focus {{ color: {TEXT}; text-decoration: underline; }}
QFrame#result {{ background: {CARD}; border: 1px solid {LINE_HI}; border-top: 2px solid {ACCENT}; border-radius: 10px; }}
QFrame#stat {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 10px; }}
QFrame#drop {{ background: {CARD}; border: 2px dashed {LINE}; border-radius: 12px; }}
QFrame#drop:hover, QFrame#drop[hot="true"] {{ border-color: {ACCENT}; background: {CARD2}; }}

/* ---------- поля ---------- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateTimeEdit, QPlainTextEdit, QListWidget {{
    background: {CARD2}; border: 1px solid {LINE}; border-radius: 8px; padding: 7px 10px;
    selection-background-color: {SEL}; min-height: 20px; }}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QDateTimeEdit:hover {{ border-color: {LINE_HI}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateTimeEdit:focus,
QPlainTextEdit:focus {{ border: 1px solid {ACCENT}; }}
QLineEdit#monoEdit {{ font-family: {MONO}; }}
QComboBox::drop-down, QDateTimeEdit::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{ background: {CARD2}; border: 1px solid {LINE}; selection-background-color: {SEL}; padding: 4px; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; border: none; }}

/* ---------- кнопки ---------- */
QPushButton {{ background: {CARD2}; border: 1px solid {LINE}; border-radius: 8px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {LINE_HI}; background: #1c2638; }}
QPushButton:focus {{ border: 1px solid {ACCENT}; }}
QPushButton:pressed {{ background: {LINE}; }}
QPushButton:disabled {{ color: {FAINT}; border-color: {LINE}; }}
QPushButton#primary {{ background: {ACCENT}; border: 1px solid {ACCENT}; color: {ON_ACCENT}; font-weight: 700; }}
QPushButton#primary:hover {{ background: {ACCENT_HI}; border-color: {ACCENT_HI}; }}
QPushButton#primary:focus {{ border: 2px solid {TEXT}; }}
QPushButton#hero {{ background: {ACCENT}; border: none; color: {ON_ACCENT}; font-weight: 700; font-size: 11.5pt;
                    padding: 12px 20px; border-radius: 10px; }}
QPushButton#hero:hover {{ background: {ACCENT_HI}; }}
QPushButton#hero:disabled {{ background: #3a3020; color: #8c7a55; }}
QPushButton#link {{ background: transparent; border: none; color: {ACCENT_HI}; padding: 2px 0; text-align: left; }}
QPushButton#link:hover {{ text-decoration: underline; }}
QToolButton {{ background: transparent; border: none; color: {MUTED}; padding: 4px 0; }}
QToolButton:hover {{ color: {TEXT}; }}
QCheckBox {{ spacing: 8px; color: {MUTED}; }}
QCheckBox:hover {{ color: {TEXT}; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {LINE_HI}; border-radius: 4px; background: {CARD2}; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url(CHECK_ICON); }}
QCheckBox:focus {{ color: {TEXT}; }}

/* ---------- таблицы ---------- */
QTabWidget::pane {{ border: none; border-top: 1px solid {LINE}; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 10px 16px 10px 12px; margin-right: 2px; border: none;
               border-bottom: 2px solid transparent; font-weight: 600; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QTabBar::tab:focus {{ color: {TEXT}; }}
QTableWidget {{ background: {CARD}; alternate-background-color: #141b27; gridline-color: transparent;
               border: 1px solid {LINE}; border-radius: 10px; selection-background-color: {SEL};
               selection-color: {TEXT}; }}
QTableWidget::item {{ padding: 3px 8px; border-bottom: 1px solid #19212e; }}
QTableWidget::item:hover {{ background: #18202d; }}
QHeaderView::section {{ background: #0e141e; color: {FAINT}; border: none; border-bottom: 1px solid {LINE};
                        padding: 8px; font-weight: 700; font-size: 8.5pt; }}
QTableCornerButton::section {{ background: {CARD}; border: none; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #283246; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: {LINE_HI}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #283246; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}

/* ---------- чат ---------- */
QPushButton#newChat {{ background: {ACCENT}; border: none; border-radius: 9px; padding: 9px 12px;
                       text-align: left; font-weight: 700; color: {ON_ACCENT}; }}
QPushButton#newChat:hover {{ background: {ACCENT_HI}; }}
QPushButton#newChat:focus {{ border: 2px solid {TEXT}; }}
QLabel#sideCaption {{ color: {FAINT}; font-size: 8pt; font-weight: 700; letter-spacing: 1px; padding: 4px 10px; }}
QFrame#sideLine {{ background: {LINE}; max-height: 1px; min-height: 1px; border: none; }}
QListWidget#history {{ background: transparent; border: none; padding: 0; }}
QListWidget#history::item {{ padding: 8px 10px; border-radius: 8px; color: {MUTED}; }}
QListWidget#history::item:hover {{ background: {CARD}; color: {TEXT}; }}
QListWidget#history::item:selected {{ background: {CARD2}; color: {TEXT}; }}
QLabel#hero {{ font-size: 24pt; font-weight: 700; letter-spacing: -0.5px; }}
QPushButton#suggest {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 10px; padding: 14px 14px;
                       text-align: left; color: {MUTED}; }}
QPushButton#suggest:hover {{ border-color: {LINE_HI}; color: {TEXT}; background: {CARD2}; }}
QPushButton#suggest:focus {{ border-color: {ACCENT}; color: {TEXT}; }}
QLabel#suggestTitle {{ color: {TEXT}; font-weight: 600; font-size: 10pt; }}
QLabel#suggestSub {{ color: {FAINT}; font-size: 9pt; }}
QFrame#userBubble {{ background: {CARD2}; border: 1px solid {LINE}; border-radius: 14px; }}
QLabel#avatar {{ background: {ACCENT}; border-radius: 8px; }}
QLabel#botText {{ font-size: 10.5pt; line-height: 150%; }}
QLabel#factValue {{ font-size: 11pt; font-weight: 600; }}
QLabel#tileValue {{ font-size: 13pt; font-weight: 700; }}
QFrame#composer {{ background: {CARD}; border: 1px solid {LINE_HI}; border-radius: 14px; }}
QFrame#composer:focus-within {{ border-color: {ACCENT}; }}
QPlainTextEdit#composerEdit {{ background: transparent; border: none; padding: 6px 4px; font-size: 10.5pt; }}
QToolButton#attach {{ font-size: 15pt; padding: 2px 6px; border-radius: 10px; }}
QToolButton#attach:hover {{ background: {CARD2}; }}
QPushButton#sendBtn {{ background: {ACCENT}; color: {ON_ACCENT}; border: none; border-radius: 10px; min-width: 36px;
                       max-width: 36px; min-height: 36px; max-height: 36px; padding: 0; }}
QPushButton#sendBtn:focus {{ border: 2px solid {TEXT}; }}
QPushButton#sendBtn:hover {{ background: {ACCENT_HI}; }}
QPushButton#sendBtn:disabled {{ background: {LINE}; color: {FAINT}; }}

QStatusBar {{ background: {SIDE}; color: {MUTED}; border-top: 1px solid {LINE}; }}
QProgressBar {{ border: none; border-radius: 4px; background: {CARD2}; max-height: 8px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QMenu {{ background: {CARD}; border: 1px solid {LINE}; padding: 6px; border-radius: 8px; }}
QMenu::item {{ padding: 7px 20px; border-radius: 6px; }}
QMenu::item:selected {{ background: {SEL}; color: {TEXT}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 8px; }}
QToolTip {{ background: {CARD2}; color: {TEXT}; border: 1px solid {LINE}; padding: 6px; }}
QSplitter::handle {{ background: transparent; }}
QSplitter#invSplit::handle {{ background: {LINE}; }}
QWidget#mapBox {{ background: {BG}; }}
QFrame#cmdBar {{ background: {SIDE}; border-bottom: 1px solid {LINE}; }}
QFrame#cmdBox {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 10px; min-height: 40px; }}
QFrame#cmdBox:hover {{ border-color: {LINE_HI}; }}
QLineEdit#cmd {{ background: transparent; border: none; padding: 8px 0; font-size: 10.5pt; }}
QLineEdit#cmd:focus {{ border: none; }}
QLabel#kbd {{ color: {FAINT}; border: 1px solid {LINE}; border-radius: 5px; padding: 1px 6px; font-size: 8pt; }}
QPushButton#ghost {{ background: transparent; border: 1px solid transparent; padding: 5px 7px; }}
QPushButton#ghost:hover {{ background: {CARD2}; border-color: {LINE}; }}
QPushButton#ghost:focus {{ border-color: {ACCENT}; }}
QMessageBox QLabel {{ font-size: 10pt; }}
"""


def apply(app):
    app.setStyle("Fusion")
    f = QFont()
    f.setFamilies(FONT)
    f.setPointSize(10)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(f)
    pal = QPalette()
    for role, col in [(QPalette.ColorRole.Window, BG), (QPalette.ColorRole.Base, CARD2),
                      (QPalette.ColorRole.AlternateBase, "#141b27"), (QPalette.ColorRole.Text, TEXT),
                      (QPalette.ColorRole.WindowText, TEXT), (QPalette.ColorRole.Button, CARD2),
                      (QPalette.ColorRole.ButtonText, TEXT), (QPalette.ColorRole.Highlight, SEL),
                      (QPalette.ColorRole.HighlightedText, TEXT), (QPalette.ColorRole.Link, ACCENT_HI),
                      (QPalette.ColorRole.PlaceholderText, FAINT), (QPalette.ColorRole.ToolTipBase, CARD2),
                      (QPalette.ColorRole.ToolTipText, TEXT)]:
        pal.setColor(role, QColor(col))
    app.setPalette(pal)
    import os
    import tempfile
    from . import icons
    chk = os.path.join(tempfile.gettempdir(), "decltracker_check.png")
    icons.pixmap("check", ON_ACCENT, 14, 1.0).save(chk)
    app.setStyleSheet(QSS.replace("CHECK_ICON", chk.replace("\\", "/")))
