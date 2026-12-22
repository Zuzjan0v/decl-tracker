"""Окно приложения: боковое меню и экраны. Главный экран — «Найти покупателя»."""
from __future__ import annotations

import csv
import os
import sys
import tempfile
import traceback
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QGridLayout, 
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog,
    QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QScrollArea, QStackedWidget, QStatusBar, QSystemTrayIcon, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from . import bonds, crypto, icons, links, ocr, theme
from .db import DB

APP_NAME = "DeclTracker"
IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.bmp *.webp)"


# ================================================================ фоновые задачи

class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int, str)


class Task(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.signals = _Signals()

    @Slot()
    def run(self):
        try:
            res = self.fn(progress=self.signals.progress.emit)
        except Exception as e:  # noqa: BLE001 — любую ошибку показываем человеку
            msg = str(e) or e.__class__.__name__
            if not isinstance(e, (crypto.ApiError, links.NovaError, ValueError)):
                msg += "\n\n" + traceback.format_exc(limit=-4)
            self.signals.failed.emit(msg)
        else:
            self.signals.done.emit(res)


# ================================================================ мелкие помощники интерфейса

def label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    return lab


def button(text: str, name: str = "", slot=None, tip: str = "", icon: str | None = None) -> QPushButton:
    ic, text = icons.split(text)          # «🔔 Следить» → иконка-колокольчик + «Следить»
    ic = icon or ic
    b = QPushButton(text)
    if name:
        b.setObjectName(name)
    if ic:
        col = theme.ON_ACCENT if name in ("primary", "hero", "newChat") else theme.MUTED
        b.setIcon(icons.icon(ic, col, theme.ON_ACCENT if name in ("primary", "hero", "newChat") else theme.TEXT, 16))
        b.setIconSize(QSize(16, 16))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if slot:
        b.clicked.connect(slot)
    if tip:
        b.setToolTip(tip)
    return b


def card(name: str = "card") -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName(name)
    lay = QVBoxLayout(f)
    lay.setContentsMargins(18, 16, 18, 16)
    lay.setSpacing(10)
    return f, lay


def page_header(title: str, sub: str, eyebrow: str = "") -> QVBoxLayout:
    lay = QVBoxLayout()
    lay.setSpacing(3)
    if eyebrow:
        lay.addWidget(label(eyebrow.upper(), "eyebrow"))
    lay.addWidget(label(title, "h1"))
    lay.addWidget(label(sub, "sub", wrap=True))
    return lay


def item(value, right=False, data=None, mono=False) -> QTableWidgetItem:
    it = QTableWidgetItem()
    if value is None:
        value = ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        it.setData(Qt.ItemDataRole.DisplayRole, value)
    else:
        it.setText(str(value))
    if right:
        it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    if data is not None:
        it.setData(Qt.ItemDataRole.UserRole, data)
    if mono:
        f = it.font()
        f.setFamily("Cascadia Mono")
        it.setFont(f)
    return it


def make_table(headers: list[str], editable=False) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setAlternatingRowColors(True)
    t.setShowGrid(False)
    t.verticalHeader().setVisible(False)
    t.verticalHeader().setDefaultSectionSize(34)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    fm = t.horizontalHeader().fontMetrics()
    for i, h in enumerate(headers):                 # заголовок никогда не обрезается, даже у пустой таблицы
        t.setColumnWidth(i, max(70, fm.horizontalAdvance(h) + 34))
    if not editable:
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    return t


def with_empty(table: QTableWidget, text: str) -> QStackedWidget:
    """Пока таблица пуста — вместо неё понятная подсказка."""
    st = QStackedWidget()
    lab = label(text, "empty", wrap=True)
    lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
    holder = QFrame()
    holder.setObjectName("card")
    QVBoxLayout(holder).addWidget(lab)
    st.addWidget(holder)
    st.addWidget(table)

    def upd(*_):
        try:
            st.setCurrentIndex(1 if table.rowCount() else 0)
        except RuntimeError:  # окно закрывается
            pass

    for sig in (table.model().rowsInserted, table.model().rowsRemoved, table.model().modelReset):
        sig.connect(upd)
    upd()
    return st


def table_to_text(t: QTableWidget, max_rows=400) -> str:
    cols = [t.horizontalHeaderItem(c).text() for c in range(t.columnCount())]
    lines = ["\t".join(cols)]
    for r in range(min(t.rowCount(), max_rows)):
        lines.append("\t".join((t.item(r, c).text() if t.item(r, c) else "") for c in range(t.columnCount())))
    if t.rowCount() > max_rows:
        lines.append(f"... {t.rowCount() - max_rows} more rows")
    return "\n".join(lines)


def fmt_amount(v: float) -> str:
    if v >= 1000:
        s = f"{v:,.2f}"
    elif v >= 1:
        s = f"{v:,.4f}".rstrip("0").rstrip(".")
    else:
        s = f"{v:.8g}"
    return s.replace(",", " ")


def fmt_delta(sec: float) -> str:
    s = abs(int(round(sec)))
    if s < 1:
        return "the same second"
    m, s2 = divmod(s, 60)
    txt = f"{m} min {s2} s" if m else f"{s2} s"
    return f"{txt} {'later' if sec > 0 else 'earlier'}"


def ago(t: datetime) -> str:
    d = datetime.now(timezone.utc) - t
    s = int(d.total_seconds())
    if s < 3600:
        return f"{max(1, s // 60)} min ago"
    if s < 86400:
        return f"{s // 3600} h ago"
    if s < 86400 * 60:
        return f"{s // 86400} d ago"
    if s < 86400 * 730:
        return f"{s // (86400 * 30)} mo ago"
    return f"{s // (86400 * 365)} y ago"


def short(addr: str) -> str:
    return f"{addr[:8]}…{addr[-6:]}" if len(addr) > 20 else addr


def open_url(url: str):
    QDesktopServices.openUrl(QUrl(url))


def copy(text: str):
    QGuiApplication.clipboard().setText(text)


def export_table(t: QTableWidget, path: str):
    headers = [t.horizontalHeaderItem(c).text() for c in range(t.columnCount())]
    data = [[(t.item(r, c).data(Qt.ItemDataRole.DisplayRole) if t.item(r, c) else "")
             for c in range(t.columnCount())] for r in range(t.rowCount())]
    if path.lower().endswith(".csv"):
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(headers)
            w.writerows(data)
        return
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
    for row in data:
        ws.append(row)
    for col in ws.columns:
        width = max(len(str(c.value or "")) for c in col)
        ws.column_dimensions[col[0].column_letter].width = min(70, max(8, width + 2))
    ws.freeze_panes = "A2"
    wb.save(path)


def save_clipboard_image(img) -> str:
    path = os.path.join(tempfile.gettempdir(), f"buyer_shot_{datetime.now():%H%M%S}.png")
    img.save(path, "PNG")
    return path


def stat_tile(title: str) -> tuple[QFrame, QLabel]:
    f = QFrame()
    f.setObjectName("stat")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(14, 10, 14, 10)
    lay.setSpacing(2)
    v = label("—", "statValue")
    lay.addWidget(v)
    lay.addWidget(label(title, "statLabel"))
    return f, v


def page_scroll(inner: QWidget) -> QScrollArea:
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setFrameShape(QFrame.Shape.NoFrame)
    sc.setWidget(inner)
    return sc


# ================================================================ экран «Кошелёк»

class WalletPage(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.setObjectName("page")
        self.win, self.db = win, win.db
        self.address = ""
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 20)
        root.setSpacing(14)
        root.addLayout(page_header("Wallet", "What the account bought and sold: all token transfers and its most frequent buys.", "Analytics"))

        bar = QHBoxLayout()
        self.addr = QLineEdit()
        self.addr.setObjectName("monoEdit")
        self.addr.setPlaceholderText("Wallet address 0x…")
        self.addr.returnPressed.connect(lambda: self.load(self.addr.text()))
        self.chain = QComboBox()
        for ch in crypto.CHAINS:
            self.chain.addItem(ch.name + ("" if ch.free else " · paid key"), ch.id)
        bar.addWidget(self.addr, 1)
        bar.addWidget(self.chain)
        bar.addWidget(button("Show", "primary", lambda: self.load(self.addr.text())))
        root.addLayout(bar)

        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        f1, self.t_bal = stat_tile("native coin balance")
        f2, self.t_in = stat_tile("token buys / receipts")
        f3, self.t_out = stat_tile("sells / sends")
        f4, self.t_last = stat_tile("last activity (your time)")
        for f in (f1, f2, f3, f4):
            tiles.addWidget(f, 1)
        root.addLayout(tiles)

        self.top = label("", "hint", wrap=True)
        root.addWidget(self.top)

        self.table = make_table(["Time (yours)", "How long ago", "Action", "Token", "Amount", "Counterparty", "Trade hash"])
        self.table.setSortingEnabled(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.cellDoubleClicked.connect(self._dbl)
        root.addWidget(with_empty(self.table, "Enter a wallet address, or click What else it bought "
                                              "in an investigation.\n\nAll its token buys and sells will appear here."), 1)
        foot = QHBoxLayout()
        foot.addWidget(button("Open on blockscan", "", lambda: self.address and open_url(
            crypto.blockscan_address_url(self.address))))
        foot.addWidget(button("🔔 Watch", "", lambda: self.address and self.win.watch(self.address, self.chain_id())))
        foot.addWidget(button("Export to Excel", "", lambda: self.win.export(self.table, "wallet")))
        foot.addStretch(1)
        foot.addWidget(button("Ask Nova AI", "", lambda: self.win.ask_nova(self.table, "wallet transfers")))
        root.addLayout(foot)

    def chain_id(self) -> int:
        return int(self.chain.currentData())

    def load(self, address: str, chain_id: int | None = None):
        a = address.strip().lower()
        if chain_id:
            self.chain.setCurrentIndex(max(0, self.chain.findData(chain_id)))
        if not (a.startswith("0x") and len(a) == 42):
            QMessageBox.warning(self, APP_NAME, "A wallet address is 0x plus 40 characters.")
            return
        self.addr.setText(a)
        ex = self.win.explorer(self.chain_id())
        if not ex:
            return

        def done(res):
            self.address = a
            trs = res["transfers"]
            inc = [t for t in trs if t.receiver.lower() == a]
            self.t_bal.setText("?" if res["balance"] is None else
                               f"{res['balance']:.4f} {crypto.chain_by_id(self.chain_id()).native}")
            self.t_in.setText(str(len(inc)))
            self.t_out.setText(str(len(trs) - len(inc)))
            self.t_last.setText(trs[0].time.astimezone().strftime("%d.%m.%Y %H:%M") if trs else "—")
            top = ", ".join(f"<b>{s['token']}</b> ×{s['count']}" for s in res["top_received"][:10])
            self.top.setText(("Most frequent buys: " + top) if top else "No token buys found.")
            if res["truncated"]:
                self.top.setText(self.top.text() + "  ·  showing the last 2,000 transfers")
            t = self.table
            t.setSortingEnabled(False)
            t.setRowCount(len(trs))
            for r, x in enumerate(trs):
                incoming = x.receiver.lower() == a
                t.setItem(r, 0, item(x.time.astimezone().strftime("%Y-%m-%d %H:%M:%S")))
                t.setItem(r, 1, item(ago(x.time)))
                t.setItem(r, 2, item("⬇ received / bought" if incoming else "⬆ sent / sold"))
                t.setItem(r, 3, item(x.token, data=x.contract))
                t.setItem(r, 4, item(round(x.amount, 6), right=True))
                t.setItem(r, 5, item(x.sender if incoming else x.receiver, mono=True))
                t.setItem(r, 6, item(x.hash, mono=True))
            t.setSortingEnabled(True)
            for c, w in enumerate((150, 110, 170, 90, 140, 380)):
                t.setColumnWidth(c, w)

        self.win.run(lambda progress: ex.wallet_activity(a, progress=progress), done, "Loading wallet")

    def _dbl(self, r, c):
        if c == 5:
            self.load(self.table.item(r, 5).text())
        elif c == 6:
            open_url(crypto.blockscan_tx_url(self.table.item(r, 6).text()))

    def _menu(self, pos):
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        r = idx.row()
        other, h = self.table.item(r, 5).text(), self.table.item(r, 6).text()
        m = QMenu(self)
        m.addAction("Open the trade on blockscan.com", lambda: open_url(crypto.blockscan_tx_url(h)))
        m.addAction("Go to the counterparty wallet", lambda: self.load(other))
        m.addAction("Copy hash", lambda: copy(h))
        m.exec(self.table.viewport().mapToGlobal(pos))


# ================================================================ экран «Декларации»

PREVIEW_COLS = [("row_no", "#"), ("owner", "Owner"), ("asset", "Asset"), ("tx_type", "Type"),
                ("tx_date", "Date"), ("notified", "Notified >30d"), ("amount_text", "Amount")]
TYPE_RU = {"purchase": "Purchase", "sale": "Sale", "sale (partial)": "Sale (partial)", "exchange": "Exchange"}
YESNO_RU = {"Yes": "Yes", "No": "No"}
BOND_VIEW = [("filer", "Owner"), ("tx_date", "Date"), ("tx_type", "Type"), ("issuer", "Issuer"),
             ("state", "State"), ("coupon", "Coupon %"), ("maturity", "Maturity"), ("amount_text", "Amount"),
             ("notified", "Notified >30d"), ("owner", "Owner"), ("row_no", "Row in report"), ("asset", "Full name")]


class ImportPreview(QDialog):
    def __init__(self, parent, filer: str, rows: list[dict], unparsed: list[str], source: str):
        super().__init__(parent)
        self.setWindowTitle("Check the recognized trades")
        self.resize(1150, 650)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.addWidget(label("Check the recognized trades", "h1"))
        lay.addWidget(label(f"Source: {source} · trades found: {len(rows)}. Double-click a cell to fix it; "
                            "untick a row to skip it.", "sub", wrap=True))
        form = QFormLayout()
        self.filer = QLineEdit(filer)
        self.filer.setPlaceholderText("For example: Donald J. Trump — the name is on the first page of the report")
        form.addRow("Report owner:", self.filer)
        lay.addLayout(form)
        self.table = make_table(["✓"] + [h for _, h in PREVIEW_COLS], editable=True)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            chk = QTableWidgetItem()
            chk.setCheckState(Qt.CheckState.Checked)
            self.table.setItem(r, 0, chk)
            for c, (key, _) in enumerate(PREVIEW_COLS, 1):
                self.table.setItem(r, c, item(row.get(key) or ""))
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(3, 540)
        lay.addWidget(self.table, 1)
        if unparsed:
            lay.addWidget(label(f"Rows not parsed: {len(unparsed)} — check them yourself or use Nova AI:", "hint"))
            box = QPlainTextEdit("\n".join(unparsed))
            box.setReadOnly(True)
            box.setMaximumHeight(100)
            lay.addWidget(box)
        bb = QDialogButtonBox()
        save = bb.addButton("Save to database", QDialogButtonBox.ButtonRole.AcceptRole)
        save.setObjectName("primary")
        bb.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _accept(self):
        if not self.filer.text().strip():
            QMessageBox.warning(self, APP_NAME, "Enter the report owner — without it you can't search trades by owner.")
            return
        self.accept()

    def result_rows(self) -> list[dict]:
        out = []
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).checkState() != Qt.CheckState.Checked:
                continue
            row = {key: self.table.item(r, c).text().strip() for c, (key, _) in enumerate(PREVIEW_COLS, 1)}
            row.update(bonds.parse_asset(row["asset"]))
            text, lo, hi = bonds.parse_amount(row["amount_text"])
            row["amount_text"] = text or row["amount_text"]
            row["amount_min"], row["amount_max"] = lo, hi
            row["tx_type"] = bonds.normalize_type(row["tx_type"]) if row["tx_type"] else ""
            out.append(row)
        return out


class BondsPage(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.setObjectName("page")
        self.win, self.db = win, win.db
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 20)
        root.setSpacing(12)
        head = QHBoxLayout()
        head.addLayout(page_header("Declarations", "Trades from public disclosures (for example OGE 278-T): who, what, when and "
                                                 "for how much. Bonds are not on-chain — the buyer is named in the report itself.", "Reports"), 1)
        root.addLayout(head)

        top = QHBoxLayout()
        top.addWidget(button("＋ Load screenshots or PDF", "primary", self.import_files))
        top.addWidget(button("PDF from a link", "", self.import_url, "For example, a report from the OGE site (extapps2.oge.gov)"))
        self.use_nova = QCheckBox("via Nova AI")
        top.addWidget(self.use_nova)
        top.addStretch(1)
        top.addWidget(button("Export to Excel", "", lambda: self.win.export(self.table, "trades")))
        top.addWidget(button("Delete selected", "", self.delete_selected))
        root.addLayout(top)

        flt = QHBoxLayout()
        self.q = QLineEdit()
        self.q.setPlaceholderText("Search: issuer, words from the name…")
        self.q.addAction(icons.icon("search", theme.FAINT, size=16), QLineEdit.ActionPosition.LeadingPosition)
        self.q.setClearButtonEnabled(True)
        self.q.setMinimumWidth(200)
        self.filer = QComboBox()
        self.filer.setMinimumWidth(150)
        self.type = QComboBox()
        self.type.addItem("All types", "")
        for k in ("purchase", "sale", "exchange"):
            self.type.addItem(TYPE_RU[k], k)
        self.state = QLineEdit()
        self.state.setPlaceholderText("State")
        self.state.setMaximumWidth(80)
        self.dfrom = QLineEdit()
        self.dfrom.setPlaceholderText("From YYYY-MM-DD")
        self.dfrom.setFixedWidth(150)
        self.dto = QLineEdit()
        self.dto.setPlaceholderText("To YYYY-MM-DD")
        self.dto.setFixedWidth(140)
        flt.addWidget(self.q, 1)
        for w in (self.filer, self.type, self.state, self.dfrom, self.dto):
            flt.addWidget(w)
        root.addLayout(flt)
        for w in (self.q, self.state, self.dfrom, self.dto):
            w.textChanged.connect(self.refresh)
        self.filer.currentIndexChanged.connect(self.refresh)
        self.type.currentIndexChanged.connect(self.refresh)

        self.table = make_table([h for _, h in BOND_VIEW])
        self.table.setSortingEnabled(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        root.addWidget(with_empty(self.table, "Trades from declarations will appear here.\n\nClick ＋ Load screenshots "
                                              "or PDF — the app reads the table, shows it for review\nand "
                                              "saves it. Then search by owner, issuer, state and date."), 1)
        foot = QHBoxLayout()
        self.summary = label("", "hint")
        foot.addWidget(self.summary, 1)
        foot.addWidget(button("Ask Nova AI", "", lambda: self.win.ask_nova(self.table, "declaration trades")))
        root.addLayout(foot)
        self.reload_filers()

    def reload_filers(self):
        cur = self.filer.currentText()
        self.filer.blockSignals(True)
        self.filer.clear()
        self.filer.addItem("All owners")
        self.filer.addItems(self.db.filers())
        self.filer.setCurrentIndex(max(0, self.filer.findText(cur)))
        self.filer.blockSignals(False)
        self.refresh()

    def refresh(self):
        rows = self.db.search_bonds(
            text=self.q.text().strip(),
            filer="" if self.filer.currentIndex() <= 0 else self.filer.currentText(),
            tx_type=self.type.currentData() or "", state=self.state.text().strip().upper(),
            date_from=self.dfrom.text().strip(), date_to=self.dto.text().strip())
        t = self.table
        t.setSortingEnabled(False)
        t.setRowCount(len(rows))
        buys = sells = lo_sum = hi_sum = 0
        open_top = False
        for r, row in enumerate(rows):
            for c, (key, _) in enumerate(BOND_VIEW):
                v = row[key]
                if key == "tx_type":
                    v = TYPE_RU.get(v or "", v)
                elif key == "notified":
                    v = YESNO_RU.get(v or "", v)
                elif key == "coupon" and v is not None:
                    v = f"{v:.2f}"
                t.setItem(r, c, item(v, right=key == "coupon", data=row["id"] if c == 0 else None))
            tt = row["tx_type"] or ""
            buys += tt.startswith("purchase")
            sells += tt.startswith("sale")
            lo_sum += row["amount_min"] or 0
            if row["amount_max"] is None:
                open_top = True
            else:
                hi_sum += row["amount_max"]
        t.setSortingEnabled(True)
        if rows:
            for c, w in enumerate((140, 95, 90, 420, 55, 70, 95, 160, 100, 55, 90)):
                t.setColumnWidth(c, w)
        self.summary.setText(f"Trades: {len(rows)} · purchases: {buys} · sales: {sells} · total by ranges: "
                             f"${lo_sum:,.0f} to ${hi_sum:,.0f}{'+' if open_top else ''}".replace(",", " "))

    def import_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Report screenshots or PDFs", "",
                                                "Reports (*.pdf *.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff)")
        if files:
            self._run_import(files, ", ".join(Path(f).name for f in files[:3]) + (" …" if len(files) > 3 else ""))

    def import_url(self):
        url, ok = QInputDialog.getText(self, "PDF from a link", "Link to the report PDF (https://…):")
        url = url.strip()
        if not ok or not url:
            return
        if not url.lower().startswith(("https://", "http://")):
            QMessageBox.warning(self, APP_NAME, "The link must start with https://")
            return

        def job(progress):
            progress(0, 0, "Downloading PDF…")
            name = Path(urllib.request.urlparse(url).path).name or "report.pdf"
            dst = Path(tempfile.mkdtemp(prefix="decl_")) / name
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 DeclTracker"})
            with urllib.request.urlopen(req, timeout=180) as r, open(dst, "wb") as f:
                f.write(r.read())
            return str(dst)

        self.win.run(job, lambda path: self._run_import([path], url), "Download")

    def _run_import(self, files: list[str], source: str):
        use_nova = self.use_nova.isChecked()
        model = self.win.nova_model(vision=True) if use_nova else ""
        if use_nova and not model:
            return

        def job(progress):
            all_rows, unparsed, filer = [], [], ""
            for fi, f in enumerate(files):
                pages = ocr.read_file(f, progress=progress)
                if use_nova and Path(f).suffix.lower() != ".pdf":
                    progress(fi, len(files), f"Nova AI is reading {Path(f).name}…")
                    res = links.nova_read_image(model, Path(f).read_bytes())
                    all_rows += res.get("rows") or []
                    filer = filer or res.get("filer") or ""
                else:
                    txs, un = bonds.parse_pages(pages)
                    all_rows += [t.as_dict() for t in txs]
                    unparsed += un
                filer = filer or bonds.guess_filer(pages, f)
            return all_rows, unparsed, filer

        def done(res):
            rows, unparsed, filer = res
            if not rows:
                QMessageBox.information(self, APP_NAME, "No trades found. Try turning on via Nova AI "
                                        "or take a larger screenshot.")
                return
            dlg = ImportPreview(self, filer, rows, unparsed, source)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                added, dup = self.db.add_report(dlg.filer.text().strip(), source, dlg.result_rows())
                self.reload_filers()
                self.win.status(f"Trades saved: {added}" + (f", duplicates skipped: {dup}" if dup else ""))

        self.win.run(job, done, "Recognition")

    def menu(self, pos):
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        r = idx.row()
        filer, issuer = self.table.item(r, 0).text(), self.table.item(r, 3).text()
        m = QMenu(self)
        m.addAction(f"All trades: {filer}", lambda: (self.q.clear(), self.filer.setCurrentIndex(
            max(0, self.filer.findText(filer)))))
        m.addAction("Who else bought this bond", lambda: (self.filer.setCurrentIndex(0), self.q.setText(issuer)))
        m.addAction("Find on EMMA (msrb.org)", lambda: (copy(issuer), self.win.status(
            "Name copied — paste it into the EMMA search"), open_url("https://emma.msrb.org/")))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def delete_selected(self):
        ids = [self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in {i.row() for i in self.table.selectedIndexes()}]
        if ids and QMessageBox.question(self, APP_NAME, f"Delete the selected trades ({len(ids)}) from the database?") \
                == QMessageBox.StandardButton.Yes:
            self.db.delete_bonds(ids)
            self.reload_filers()


# ================================================================ экран «Настройки»

class SettingsPage(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.setObjectName("page")
        self.win, self.db = win, win.db
        inner = QWidget()
        inner.setObjectName("page")
        root = QVBoxLayout(inner)
        root.setContentsMargins(28, 24, 28, 20)
        root.setSpacing(16)
        root.addLayout(page_header("Settings", "Connections. Everything is stored only on this computer.", "App"))

        c1, L1 = card()
        L1.addWidget(label("Etherscan key (for blockchain search)", "section"))
        L1.addWidget(label("Free key: etherscan.io → API Keys. blockscan.com uses the same key.", "hint", wrap=True))
        row = QHBoxLayout()
        self.key = QLineEdit(self.db.get_setting("etherscan_key"))
        self.key.setObjectName("monoEdit")
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("paste the key — it saves right away")
        self.key.textChanged.connect(lambda t: (self.db.set_setting("etherscan_key", t.strip()), win.refresh_chips()))
        show = QCheckBox("show")
        show.toggled.connect(lambda on: self.key.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        row.addWidget(self.key, 1)
        row.addWidget(show)
        row.addWidget(button("Check key", "primary", self.check_key))
        L1.addLayout(row)
        self.key_state = label("", "hint", wrap=True)
        L1.addWidget(self.key_state)
        L1.addWidget(button("Get a key →", "link", lambda: open_url("https://etherscan.io/myapikey")))
        nets = " · ".join(f"{c.name} ✓" for c in crypto.CHAINS if c.free and c.source == "etherscan")
        L1.addWidget(label("Works with a free key: " + nets + ". BNB Chain and Avalanche need a paid key.",
                           "faint", wrap=True))
        root.addWidget(c1)

        c0, L0 = card()
        L0.addWidget(label("Data sources", "section"))
        L0.addWidget(label("To get more data and cross-check it, the app uses several "
                           "public sources. Only Etherscan needs a key.", "hint", wrap=True))
        g = QGridLayout()
        g.setHorizontalSpacing(18)
        g.setVerticalSpacing(6)
        for r, (name, what) in enumerate([
                ("Etherscan", "Ethereum, Arbitrum, Polygon, Linea — trades, wallets, contracts"),
                ("Blockscout", "Optimism; fallback for Ethereum if Etherscan fails (no key)"),
                ("Base node", "Base — trades by coin and time straight from the chain (no key)"),
                ("mempool.space", "the real Bitcoin network — large BTC transfers by block (no key)"),
                ("GeckoTerminal", "DEX prices, pools and charts"),
                ("DexScreener", "second price: cross-check with GeckoTerminal; > 5% apart — price not trusted"),
                ("Binance", "ETH, BTC and other coin prices (1-minute candles)")]):
            g.addWidget(label(name, "factValue"), r, 0)
            g.addWidget(label(what, "hint", wrap=True), r, 1)
        g.setColumnStretch(1, 1)
        L0.addLayout(g)
        root.addWidget(c0)

        c2, L2 = card()
        L2.addWidget(label("Nova AI (local AI)", "section"))
        L2.addWidget(label("Reads hard screenshots and answers questions about tables. Works offline.",
                           "hint", wrap=True))
        r2 = QHBoxLayout()
        self.nova_state = label("", "hint")
        self.model = QComboBox()
        self.model.setMinimumWidth(220)
        self.model.currentTextChanged.connect(lambda t: t and self.db.set_setting("nova_model", t))
        r2.addWidget(label("Model:", "hint"))
        r2.addWidget(self.model)
        r2.addWidget(button("Check", "", self.check_nova))
        r2.addStretch(1)
        L2.addLayout(r2)
        L2.addWidget(self.nova_state)
        always = QCheckBox("Always read screenshots with Nova AI (otherwise only when built-in recognition isn't enough)")
        always.setChecked(self.db.get_setting("always_nova", "0") == "1")
        always.toggled.connect(lambda on: self.db.set_setting("always_nova", "1" if on else "0"))
        L2.addWidget(always)
        root.addWidget(c2)

        cw, Lw = card()
        Lw.addWidget(label("Watching and alerts", "section"))
        Lw.addWidget(label("Watch and signals checks watched wallets every 30 seconds and reports "
                           "trades with a Windows notification.", "hint", wrap=True))
        bg = QCheckBox("Keep watching in the background when the window is closed (tray icon). To quit, right-click "
                       "the icon → Exit.")
        bg.setChecked(self.db.get_setting("bg_watch", "1") == "1")
        bg.toggled.connect(lambda on: self.db.set_setting("bg_watch", "1" if on else "0"))
        Lw.addWidget(bg)
        root.addWidget(cw)

        c3, L3 = card()
        L3.addWidget(label("Data", "section"))
        L3.addWidget(label(f"Trade database and settings: {self.db.path}", "hint", wrap=True))
        L3.addWidget(button("Open folder", "", lambda: open_url(QUrl.fromLocalFile(str(self.db.path.parent)).toString())))
        root.addWidget(c3)
        root.addStretch(1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(page_scroll(inner))
        self.check_nova(quiet=True)

    def check_key(self):
        k = self.key.text().strip()
        if not k:
            self.key_state.setText("No key entered.")
            return

        def job(progress):
            res = {}
            for c in [c for c in crypto.CHAINS if c.source == "etherscan" and c.free][:3]:
                try:
                    crypto.Explorer(k, c.id).block_by_time(int(datetime.now(timezone.utc).timestamp()) - 3600)
                    res[c.name] = True
                except crypto.ApiError as e:
                    res[c.name] = str(e)
            return res

        def done(res):
            ok = [n for n, v in res.items() if v is True]
            bad = {n: v for n, v in res.items() if v is not True}
            txt = (f"<span style='color:{theme.GOOD}'>●</span> Key works: " + ", ".join(ok)) if ok else \
                f"<span style='color:{theme.BAD}'>●</span> Key rejected."
            if bad:
                txt += "  ·  " + "; ".join(f"{n}: {v}" for n, v in bad.items())
            self.key_state.setText(txt)
            self.win.refresh_chips()

        self.win.run(job, done, "Key check")

    def check_nova(self, quiet=False):
        models = links.nova_models()
        self.model.blockSignals(True)
        self.model.clear()
        self.model.addItems([m["name"] for m in models])
        want = links.pick_model(models, wanted=self.db.get_setting("nova_model"))
        if want:
            self.model.setCurrentText(want)
        self.model.blockSignals(False)
        self.nova_state.setText(f"<span style='color:{theme.GOOD}'>●</span> Nova AI is running, models: {len(models)}"
                                if models else f"<span style='color:{theme.FAINT}'>○</span> Nova AI is not running — "
                                "start Nova AI (Ollama)")
        self.win.refresh_chips()


# ================================================================ диалоги

class AskDialog(QDialog):
    def __init__(self, win: "MainWindow", table: QTableWidget, what: str):
        super().__init__(win)
        self.win, self.table, self.what = win, table, what
        self.setWindowTitle("Ask Nova AI")
        self.resize(760, 540)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.addWidget(label("Ask Nova AI", "h1"))
        lay.addWidget(label(f"Nova AI will answer from the data: {what} ({table.rowCount()} rows). Runs locally.",
                            "sub", wrap=True))
        row = QHBoxLayout()
        self.q = QLineEdit()
        self.q.setPlaceholderText("For example: which tokens does it buy most often? at what time?")
        self.q.returnPressed.connect(self.ask)
        row.addWidget(self.q, 1)
        self.b = button("Ask", "primary", self.ask)
        row.addWidget(self.b)
        lay.addLayout(row)
        self.answer = QPlainTextEdit()
        self.answer.setReadOnly(True)
        self.answer.setPlaceholderText("The answer will appear here")
        lay.addWidget(self.answer, 1)
        r2 = QHBoxLayout()
        r2.addWidget(button("Copy answer", "", lambda: copy(self.answer.toPlainText())))
        r2.addStretch(1)
        r2.addWidget(button("Close", "", self.accept))
        lay.addLayout(r2)

    def ask(self):
        q = self.q.text().strip()
        if not q:
            return
        model = self.win.nova_model()
        if not model:
            return
        data = table_to_text(self.table)
        self.b.setEnabled(False)
        self.answer.setPlainText("Nova AI is thinking…")

        def done(ans):
            self.b.setEnabled(True)
            self.answer.setPlainText(ans)

        def fail(msg):
            self.b.setEnabled(True)
            self.answer.setPlainText(msg)

        self.win.run(lambda progress: links.nova_analyze(model, q, data), done, f"Nova AI ({model})", on_fail=fail)


# ================================================================ главное окно

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        from .chat import ChatPage  # чат использует помощники этого модуля
        self._ChatPage = ChatPage
        self.db = DB()
        self.pool = QThreadPool.globalInstance()
        self._tasks: set[Task] = set()
        self.setWindowTitle(APP_NAME)
        self.resize(1360, 880)
        self.setMinimumSize(1000, 640)

        central = QWidget()
        h = QHBoxLayout(central)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(248)
        S = QVBoxLayout(side)
        S.setContentsMargins(12, 16, 12, 12)
        S.setSpacing(3)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        logo = QLabel()
        logo.setObjectName("logo")
        logo.setFixedSize(34, 34)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setPixmap(icons.pixmap("search", theme.ON_ACCENT, 18))
        brand.addWidget(logo)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label("DeclTracker", "brand"))
        names.addWidget(label("on-chain analytics", "brandSub"))
        brand.addLayout(names, 1)
        S.addLayout(brand)
        S.addSpacing(14)
        self.pages = QStackedWidget()
        self.pages.setObjectName("pages")
        from .edgeui import EdgePage
        from .radarui import RadarPage
        self.radar = RadarPage(self)
        self.edge = EdgePage(self)
        self.watchp = self.edge
        self.bonds = BondsPage(self)
        self.settings = SettingsPage(self)
        self.wallet = WalletPage(self)       # полная история и экспорт — открывается из расследования
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        navs = []
        for i, (ic, text, page) in enumerate([("activity", "Radar", self.radar), ("bell", "Watch and signals", self.edge),
                                              ("file", "Declarations", self.bonds), ("sliders", "Settings", self.settings)]):
            self.pages.addWidget(page)
            b = QPushButton("  " + text)
            b.setIcon(icons.icon(ic, theme.MUTED, theme.ACCENT))
            b.setIconSize(QSize(18, 18))
            b.setShortcut(f"Ctrl+{i + 1}")
            b.setToolTip(f"{text} (Ctrl+{i + 1})")
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.nav.addButton(b, i)
            navs.append(b)
        self.pages.addWidget(self.wallet)
        for b in navs[:2]:
            S.addWidget(b)
        S.addSpacing(12)
        cap = QHBoxLayout()
        cap.addWidget(label("INVESTIGATIONS", "sideCaption"))
        cap.addStretch(1)
        new = button("", "ghost", self.new_chat, icon="plus", tip="New investigation (Ctrl+N)")
        new.setShortcut("Ctrl+N")
        new.setAccessibleName("New investigation")
        cap.addWidget(new)
        S.addLayout(cap)
        self.history = QListWidget()
        self.history.setObjectName("history")
        self.history.itemClicked.connect(lambda it: self._show_chat(it.data(Qt.ItemDataRole.UserRole)))
        S.addWidget(self.history, 1)
        line = QFrame()
        line.setObjectName("sideLine")
        S.addWidget(line)
        S.addSpacing(4)
        for b in navs[2:]:
            S.addWidget(b)
        self.nav.idClicked.connect(self.go)
        S.addSpacing(8)
        self.chip_key = label("", "chip")
        self.chip_nova = label("", "chip")
        S.addWidget(self.chip_key)
        S.addWidget(self.chip_nova)
        h.addWidget(side)
        mainc = QWidget()
        mv = QVBoxLayout(mainc)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.setSpacing(0)
        mv.addWidget(self._command_bar())
        mv.addWidget(self.pages, 1)
        h.addWidget(mainc, 1)
        self.setAcceptDrops(True)
        self.setCentralWidget(central)

        sb = QStatusBar()
        self.progress = QProgressBar()
        self.progress.setFixedWidth(200)
        self.progress.setTextVisible(False)
        self.progress.hide()
        sb.addPermanentWidget(self.progress)
        self.setStatusBar(sb)
        self.refresh_chips()
        self.go(0)
        self._quitting = False
        self._tray_hint = False
        self.tray = QSystemTrayIcon(self)
        ico = resource("app.ico")
        self.tray.setIcon(QIcon(ico) if os.path.exists(ico) else self.style().standardIcon(
            self.style().StandardPixmap.SP_ComputerIcon))
        self.tray.setToolTip(APP_NAME + " — watching wallets")
        tm = QMenu(self)
        a_open = QAction("Open", self)
        a_open.triggered.connect(self.show_from_tray)
        a_sig = QAction("Signals", self)
        a_sig.triggered.connect(lambda: (self.show_from_tray(), self.go_edge(0)))
        a_quit = QAction("Exit", self)
        a_quit.triggered.connect(self.quit_app)
        for a in (a_open, a_sig, a_quit):
            tm.addAction(a)
        self.tray.setContextMenu(tm)
        self.tray.activated.connect(lambda r: self.show_from_tray()
                                    if r == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.messageClicked.connect(lambda: (self.show_from_tray(), self.go_edge(0)))
        self.tray.show()

    # ---------- строка-команда: единый вход для любого запроса
    def _command_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("cmdBar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(20, 10, 20, 10)
        lay.setSpacing(8)
        box = QFrame()
        box.setObjectName("cmdBox")
        bl = QHBoxLayout(box)
        bl.setContentsMargins(12, 0, 6, 0)
        bl.setSpacing(8)
        ico = QLabel()
        ico.setPixmap(icons.pixmap("search", theme.FAINT, 18))
        bl.addWidget(ico)
        self.cmd = QLineEdit()
        self.cmd.setObjectName("cmd")
        self.cmd.setPlaceholderText("Screenshot, hash, address or a question — “who sold bitcoin in the last 15 minutes”")
        self.cmd.setAccessibleName("Search bar")
        self.cmd.returnPressed.connect(self._cmd_go)
        bl.addWidget(self.cmd, 1)
        bl.addWidget(label("Ctrl+K", "kbd"), 0, Qt.AlignmentFlag.AlignVCenter)
        clip = button("", "ghost", self._cmd_pick, icon="clip", tip="Choose screenshots")
        clip.setAccessibleName("Choose screenshots")
        bl.addWidget(clip)
        QApplication.instance().focusChanged.connect(lambda _o, n: box.setStyleSheet(
            f"QFrame#cmdBox {{ border-color: {theme.ACCENT}; }}" if n is self.cmd else ""))
        lay.addWidget(box, 1)
        lay.addWidget(button("Analyze", "primary", self._cmd_go, icon="search"))
        sc = QShortcut(QKeySequence("Ctrl+K"), self)
        sc.activated.connect(lambda: (self.cmd.setFocus(), self.cmd.selectAll()))
        paste = QShortcut(QKeySequence.StandardKey.Paste, self.cmd)
        paste.setContext(Qt.ShortcutContext.WidgetShortcut)
        paste.activated.connect(self._cmd_paste)
        return bar

    def _cmd_paste(self):
        md = QApplication.clipboard().mimeData()
        if md.hasImage() and not md.hasText():
            self.investigate(images=[save_clipboard_image(md.imageData())])
        else:
            self.cmd.paste()

    def _cmd_go(self):
        t = self.cmd.text().strip()
        if t:
            self.cmd.clear()
            self.investigate(t)
        else:
            self.cmd.setFocus()

    def _cmd_pick(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Trade screenshots", "", IMAGE_FILTER)
        if files:
            self.investigate(images=files)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasImage():
            e.acceptProposedAction()

    def dropEvent(self, e):
        md = e.mimeData()
        files = [u.toLocalFile() for u in md.urls() if u.isLocalFile()] if md.hasUrls() else []
        if files:
            self.investigate(images=files)
        elif md.hasImage():
            self.investigate(images=[save_clipboard_image(md.imageData())])

    def _fresh_investigation(self):
        cur = self.pages.currentWidget()
        if isinstance(cur, self._ChatPage) and cur.hero.isVisible() and not cur.busy:
            return cur
        self.new_chat()
        return self.pages.currentWidget()

    def investigate(self, text: str = "", images: list[str] | None = None):
        """Любой запрос открывает расследование: карта денег слева, проверенные подробности справа."""
        chat = self._fresh_investigation()
        self._show_chat(chat)
        if images:
            chat.on_images(images)
        elif text:
            chat.on_text(text)

    def investigate_wallet(self, address: str, chain_id: int | None = None):
        chat = self._fresh_investigation()
        self._show_chat(chat)
        chat.show_wallet(address, chain_id)

    # ---------- чаты
    def new_chat(self):
        cur = self.pages.currentWidget()
        if isinstance(cur, self._ChatPage) and cur.hero.isVisible():
            self._show_chat(cur)  # пустой чат уже открыт
            return
        chat = self._ChatPage(self)
        chat.titled.connect(self._retitle)
        self.pages.addWidget(chat)
        self._show_chat(chat)
        chat.composer.edit.setFocus()

    def _show_chat(self, chat):
        self.pages.setCurrentWidget(chat)
        checked = self.nav.checkedButton()
        if checked:
            self.nav.setExclusive(False)
            checked.setChecked(False)
            self.nav.setExclusive(True)
        for i in range(self.history.count()):
            it = self.history.item(i)
            it.setSelected(it.data(Qt.ItemDataRole.UserRole) is chat)

    def _retitle(self, chat, title: str):
        for i in range(self.history.count()):
            it = self.history.item(i)
            if it.data(Qt.ItemDataRole.UserRole) is chat:
                ic, title = icons.split(title)
                it.setText(title)
                it.setIcon(icons.icon(ic or "chat", theme.FAINT, theme.ACCENT, 16))
                return
        ic, title = icons.split(title)
        it = QListWidgetItem(title)
        it.setIcon(icons.icon(ic or "chat", theme.FAINT, theme.ACCENT, 16))
        it.setData(Qt.ItemDataRole.UserRole, chat)
        self.history.insertItem(0, it)
        it.setSelected(True)

    # ---------- навигация
    def go(self, i: int):
        self.pages.setCurrentIndex(i)
        self.nav.button(i).setChecked(True)
        self.history.clearSelection()
        if self.pages.currentWidget() is self.watchp:
            self.watchp.reload()

    def open_wallet(self, address: str, chain_id: int | None = None):
        self.pages.setCurrentWidget(self.wallet)
        checked = self.nav.checkedButton()
        if checked:
            self.nav.setExclusive(False)
            checked.setChecked(False)
            self.nav.setExclusive(True)
        self.history.clearSelection()
        self.wallet.load(address, chain_id or 1)

    def watch(self, address: str, chain_id: int):
        text, ok = QInputDialog.getText(self, "Watch", f"Label for {short(address)} (optional):")
        if ok:
            self.db.save_wallet(address, chain_id, text.strip())
            self.db.wallet_set(address, chain_id, alerts=1)
            self.edge.reload()
            self.edge.watcher.start()
            self.status("Wallet watched — you'll be alerted when it buys or sells (Watch and signals).")

    def go_edge(self, tab: int = 0):
        self.go(1)
        self.edge.tabs.setCurrentIndex(tab)

    def notify(self, title: str, text: str):
        self.tray.showMessage(title, text, QSystemTrayIcon.MessageIcon.Information, 15000)
        QApplication.alert(self)

    def show_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_app(self):
        self._quitting = True
        self.tray.hide()
        QApplication.quit()

    def closeEvent(self, e):
        watching = self.db.get_setting("watch_on", "1") == "1" and self.edge.watcher.targets()
        if not self._quitting and self.db.get_setting("bg_watch", "1") == "1" and watching:
            e.ignore()
            self.hide()
            if not self._tray_hint:
                self._tray_hint = True
                self.tray.showMessage(APP_NAME, "The app keeps watching wallets in the background. To open it, "
                                      "click the tray icon; to quit, right-click → Exit.",
                                      QSystemTrayIcon.MessageIcon.Information, 8000)
            return
        self.tray.hide()
        e.accept()
        QApplication.quit()

    def refresh_chips(self):
        if not hasattr(self, "chip_key"):  # меню ещё строится
            return
        key = self.db.get_setting("etherscan_key")
        self.chip_key.setText("● Etherscan connected" if key else "○ No Etherscan key")
        self.chip_key.setStyleSheet(f"color: {theme.GOOD if key else theme.WARN};")
        nova = bool(links.nova_models())
        self.chip_nova.setText("● Nova AI running" if nova else "○ Nova AI not running")
        self.chip_nova.setStyleSheet(f"color: {theme.GOOD if nova else theme.FAINT};")

    # ---------- общее
    def status(self, text: str):
        self.statusBar().showMessage(text, 20000)

    def explorer(self, chain_id: int) -> crypto.Explorer | None:
        key = self.db.get_setting("etherscan_key")
        if not key:
            QMessageBox.information(self, APP_NAME, "First paste your Etherscan key in Settings.")
            self.go(3)
            return None
        ch = crypto.chain_by_id(chain_id)
        if not ch.free:
            self.status(f"{ch.name}: this network may not work with a free Etherscan key.")
        return crypto.Explorer(key, chain_id)

    def run(self, fn, on_done, title: str, on_fail=None, on_progress=None):
        task = Task(fn)
        self._tasks.add(task)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.status(f"{title}…")

        def prog(i, n, msg):
            if n:
                self.progress.setRange(0, n)
                self.progress.setValue(i)
            if msg:
                self.status(msg)
            if on_progress:
                on_progress(i, n, msg)

        def finish():
            self._tasks.discard(task)
            if not self._tasks:
                self.progress.hide()

        def ok(res):
            finish()
            self.status(f"{title}: done")
            on_done(res)

        def bad(msg):
            finish()
            self.status(f"{title}: error")
            if on_fail:
                on_fail(msg)
            else:
                QMessageBox.warning(self, APP_NAME, msg)

        task.signals.progress.connect(prog)
        task.signals.done.connect(ok)
        task.signals.failed.connect(bad)
        self.pool.start(task)

    def nova_model(self, vision=False) -> str:
        models = links.nova_models()
        if not models:
            QMessageBox.information(self, APP_NAME, "Nova AI is not running. Start Nova AI (Ollama) and try again.")
            return ""
        m = links.pick_model(models, vision=vision, wanted="" if vision else self.db.get_setting("nova_model"))
        if not m:
            QMessageBox.information(self, APP_NAME, "Nova AI has no model that can read images.")
        return m

    def ask_nova(self, table: QTableWidget, what: str):
        if not table.rowCount():
            QMessageBox.information(self, APP_NAME, "The table is empty — nothing for Nova AI to analyze.")
            return
        AskDialog(self, table, what).exec()

    def export(self, table: QTableWidget, name: str):
        if not table.rowCount():
            QMessageBox.information(self, APP_NAME, "The table is empty — nothing to export.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save", f"{name}_{datetime.now():%Y-%m-%d}.xlsx",
                                              "Excel (*.xlsx);;CSV (*.csv)")
        if path:
            export_table(table, path)
            self.status(f"Saved: {path}")


def resource(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def main():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DeclTracker.App")
        except Exception:  # noqa: BLE001
            pass
    app = QApplication(sys.argv)
    theme.apply(app)
    app.setApplicationName(APP_NAME)
    ico = resource("app.ico")
    if os.path.exists(ico):
        app.setWindowIcon(QIcon(ico))
    w = MainWindow()
    w.show()
    sys.exit(app.exec())
