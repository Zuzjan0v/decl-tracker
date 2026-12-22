"""Главный экран в виде чата: бросили скриншот — получили аккаунт, сумму, время и график."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from PySide6.QtCore import QDateTime, QMargins, QSize, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QKeySequence, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
    QSplitter, QTableWidget, QToolButton, QVBoxLayout, QWidget,
)

from .flow import FlowLayout
from . import btc, crypto, finder, icons, links, mapview, owner, theme
from .app import (IMAGE_FILTER, ago, button, card, copy, label, make_table, item, open_url, save_clipboard_image,
                  short)

if TYPE_CHECKING:
    from .app import MainWindow

COLUMN = 860  # ширина ленты сообщений, как в чат-приложениях


def chart_view(candles: list, when: datetime, price: float | None, title: str, height: int = 300):
    """Свечной график: голубая линия — момент сделки, жёлтая — цена сделки."""
    from PySide6.QtCharts import (QCandlestickSeries, QCandlestickSet, QChart, QChartView, QDateTimeAxis,
                                  QLineSeries, QValueAxis)
    chart = QChart()
    chart.setTheme(QChart.ChartTheme.ChartThemeDark)
    chart.setBackgroundBrush(QColor(theme.CARD))
    chart.setBackgroundRoundness(8)
    chart.setTitle(title)
    chart.setTitleBrush(QColor(theme.MUTED))
    chart.setMargins(QMargins(6, 6, 6, 6))
    chart.legend().setVisible(False)
    s = QCandlestickSeries()
    s.setIncreasingColor(QColor(theme.GOOD))
    s.setDecreasingColor(QColor(theme.BAD))
    s.setBodyOutlineVisible(False)
    lo = min(c.low for c in candles)
    hi = max(c.high for c in candles)
    if price:
        lo, hi = min(lo, price), max(hi, price)
    pad = (hi - lo) * 0.08 or hi * 0.01
    shift = QDateTime.fromMSecsSinceEpoch(int(when.timestamp() * 1000)).offsetFromUtc() * 1000
    ms = lambda d: d.timestamp() * 1000 - shift  # noqa: E731 — подписи оси в UTC
    for c in candles:
        s.append(QCandlestickSet(c.open, c.high, c.low, c.close, ms(c.time)))
    chart.addSeries(s)
    step = (candles[1].time - candles[0].time).total_seconds() * 1000 if len(candles) > 1 else 60_000
    t0, t1 = ms(candles[0].time) - step, ms(candles[-1].time) + step
    extra = []
    tl = QLineSeries()
    tl.append(ms(when), lo - pad)
    tl.append(ms(when), hi + pad)
    tl.setPen(QPen(QColor(theme.INFO), 2, Qt.PenStyle.DashLine))
    extra.append(tl)
    if price:
        pl = QLineSeries()
        pl.append(t0, price)
        pl.append(t1, price)
        pl.setPen(QPen(QColor(theme.ACCENT), 1.5, Qt.PenStyle.DashLine))
        extra.append(pl)
    for e in extra:
        chart.addSeries(e)
    ax = QDateTimeAxis()
    ax.setFormat("HH:mm")
    ax.setTickCount(7)
    ax.setRange(QDateTime.fromMSecsSinceEpoch(int(t0)), QDateTime.fromMSecsSinceEpoch(int(t1)))
    ay = QValueAxis()
    ay.setRange(lo - pad, hi + pad)
    ay.setLabelFormat("%.6g")
    for a_ in (ax, ay):
        a_.setGridLineColor(QColor(theme.LINE))
        a_.setLinePenColor(QColor(theme.LINE))
        a_.setLabelsColor(QColor(theme.FAINT))
    chart.addAxis(ax, Qt.AlignmentFlag.AlignBottom)
    chart.addAxis(ay, Qt.AlignmentFlag.AlignRight)
    for x in [s, *extra]:
        x.attachAxis(ax)
        x.attachAxis(ay)
    v = QChartView(chart)
    v.setRenderHint(QPainter.RenderHint.Antialiasing)
    v.setFixedHeight(height + 40)
    v.setStyleSheet("background: transparent;")
    return v


# ================================================================ сообщения

def _spam(symbol: str, name: str) -> bool:
    return owner._looks_spam(symbol, name)


def fold(title: str, w: QWidget, opened: bool = False) -> QWidget:
    """Сворачиваемый блок: длинные таблицы не мешают, раскрываются по щелчку."""
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    b = QPushButton()
    b.setObjectName("fold")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setCheckable(True)
    b.setChecked(opened)

    def sync(on):
        b.setText(("▾  " if on else "▸  ") + title)
        w.setVisible(on)
    b.toggled.connect(sync)
    lay.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
    lay.addWidget(w)
    sync(opened)
    return box


def summary_card(lines: list[str]) -> QFrame:
    """Блок «Коротко»: главное простыми словами, до всех таблиц."""
    c = QFrame()
    c.setObjectName("summary")
    L = QVBoxLayout(c)
    L.setContentsMargins(16, 12, 16, 12)
    L.setSpacing(4)
    L.addWidget(label("SUMMARY", "summaryHead"))
    for ln in lines:
        x = label(ln, "summaryLine", wrap=True)
        x.setTextFormat(Qt.TextFormat.RichText)
        x.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        L.addWidget(x)
    return c


class UserMsg(QWidget):
    def __init__(self, text: str = "", image: str = ""):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.addStretch(1)
        bubble = QFrame()
        bubble.setObjectName("userBubble")
        b = QVBoxLayout(bubble)
        b.setContentsMargins(14, 10, 14, 10)
        if image:
            pm = QPixmap(image)
            if not pm.isNull():
                img = QLabel()
                img.setPixmap(pm.scaled(QSize(420, 260), Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))
                b.addWidget(img)
        if text:
            t = label(text, "", wrap=True)
            t.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            t.setMaximumWidth(560)
            t.setMinimumWidth(min(560, t.fontMetrics().horizontalAdvance(text) + 4))
            b.addWidget(t)
        lay.addWidget(bubble)


class BotMsg(QWidget):
    """Ответ программы: текст + любые вложенные виджеты (карточки, график, таблица)."""

    def __init__(self, text: str = ""):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        av = label("", "avatar")
        av.setFixedSize(28, 28)
        av.setAlignment(Qt.AlignmentFlag.AlignCenter)
        av.setPixmap(icons.pixmap("search", theme.ON_ACCENT, 15))
        lay.addWidget(av, 0, Qt.AlignmentFlag.AlignTop)
        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        lay.addLayout(self.body, 1)
        self.text = label(text, "botText", wrap=True)
        self.text.setTextFormat(Qt.TextFormat.RichText)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.text.setOpenExternalLinks(True)
        self.body.addWidget(self.text)
        self.status = label("", "faint")
        self.status.hide()
        self.body.addWidget(self.status)

    def set_text(self, t: str):
        self.text.setText(t)

    def set_status(self, t: str):
        self.status.setText((f"<span style='color:{theme.ACCENT}'>●</span>  " + t) if t else "")
        self.status.setVisible(bool(t))

    def add(self, w: QWidget):
        self.body.addWidget(w)


# ================================================================ поле ввода

class Composer(QFrame):
    send = Signal(str)
    image = Signal(str)
    images = Signal(list)

    def __init__(self):
        super().__init__()
        self.setObjectName("composer")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 8, 8)
        lay.setSpacing(8)
        self.attach = QToolButton()
        self.attach.setIcon(icons.icon("clip", theme.MUTED, theme.TEXT, 20))
        self.attach.setIconSize(QSize(20, 20))
        self.attach.setObjectName("attach")
        self.attach.setToolTip("Attach screenshot")
        self.attach.setCursor(Qt.CursorShape.PointingHandCursor)
        self.attach.clicked.connect(self._pick)
        self.edit = _Edit(self)
        self.edit.setPlaceholderText("Drop one or more screenshots, paste (Ctrl+V) a hash or address, or ask a question…")
        self.go = QPushButton()
        self.go.setIcon(icons.icon("send", theme.ON_ACCENT, size=18))
        self.go.setIconSize(QSize(18, 18))
        self.go.setAccessibleName("Send")
        self.go.setObjectName("sendBtn")
        self.go.setCursor(Qt.CursorShape.PointingHandCursor)
        self.go.setToolTip("Send (Enter)")
        self.go.clicked.connect(self._send)
        lay.addWidget(self.attach, 0, Qt.AlignmentFlag.AlignBottom)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.go, 0, Qt.AlignmentFlag.AlignBottom)

    def _pick(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Trade screenshots (you can pick several)", "",
                                                IMAGE_FILTER)
        if paths:
            self.images.emit(paths)

    def _send(self):
        t = self.edit.toPlainText().strip()
        if t:
            self.edit.clear()
            self.send.emit(t)

    def set_busy(self, busy: bool):
        self.go.setEnabled(not busy)
        self.attach.setEnabled(not busy)


class _Edit(QPlainTextEdit):
    def __init__(self, owner: Composer):
        super().__init__()
        self.owner = owner
        self.setObjectName("composerEdit")
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().contentsChanged.connect(self._grow)
        self._grow()

    def _grow(self):
        lines = max(1, min(6, int(self.document().size().height())))
        self.setFixedHeight(22 * lines + 14)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.owner._send()
            return
        if e.matches(QKeySequence.StandardKey.Paste):
            md = QGuiApplication.clipboard().mimeData()
            if md.hasImage():
                self.owner.image.emit(save_clipboard_image(QGuiApplication.clipboard().image()))
                return
            files = [u.toLocalFile() for u in md.urls() if u.isLocalFile()] if md.hasUrls() else []
            if files:
                self.owner.images.emit(files)
                return
        super().keyPressEvent(e)


# ================================================================ экран чата

class ChatPage(QWidget):
    titled = Signal(object, str)

    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.setObjectName("page")
        self.setAcceptDrops(True)
        self.win, self.db = win, win.db
        self.pending: finder.Clues | None = None
        self.last_found: finder.Found | None = None
        self.context_text = ""
        self.busy = False
        self.queue: list[str] = []          # скриншоты, ждущие очереди
        self.batch: dict | None = None      # текущая пачка: строки итоговой таблицы
        self.followups: list = []           # что сделать автоматически после текущего поиска

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setObjectName("invSplit")
        self.split.setHandleWidth(1)
        self.map = mapview.MoneyMap()
        self.map.clicked.connect(self._map_click)
        mapbox = QWidget()
        mapbox.setObjectName("mapBox")
        ml = QVBoxLayout(mapbox)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(0)
        mbar = QHBoxLayout()
        mbar.setContentsMargins(16, 10, 10, 6)
        mbar.addWidget(label("MONEY MAP", "eyebrow"))
        mbar.addStretch(1)
        mbar.addWidget(label("click a wallet to expand · scroll to zoom", "faint"))
        mbar.addWidget(button("", "ghost", lambda: self.map.relax(60), icon="refresh", tip="Re-arrange the map"))
        ml.addLayout(mbar)
        ml.addWidget(self.map, 1)
        legend = QHBoxLayout()
        legend.setContentsMargins(16, 4, 16, 8)
        legend.setSpacing(14)
        for col, t in ((theme.GOOD, "bought"), (theme.BAD, "sold"), (theme.MUTED, "funded"),
                       (theme.INFO, "linked"), (theme.FAINT, "holds")):
            legend.addWidget(label(f"<span style='color:{col}'>━</span> {t}", "faint"))
        legend.addStretch(1)
        ml.addLayout(legend)
        self.split.addWidget(mapbox)
        right = QWidget()
        right.setObjectName("page")
        right.setMinimumWidth(560)
        self.split.addWidget(right)
        self.split.setStretchFactor(0, 4)
        self.split.setStretchFactor(1, 5)
        self.split.setCollapsible(1, False)
        outer.addWidget(self.split)
        root = QVBoxLayout(right)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        holder.setObjectName("page")
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(16, 16, 16, 16)
        hl.addStretch(1)
        self.column = QWidget()
        self.column.setMaximumWidth(COLUMN)
        self.column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.feed = QVBoxLayout(self.column)
        self.feed.setContentsMargins(0, 0, 0, 0)
        self.feed.setSpacing(8)
        self.feed.addStretch(1)
        hl.addWidget(self.column, 100)
        hl.addStretch(1)
        self.scroll.setWidget(holder)
        self.scroll.verticalScrollBar().rangeChanged.connect(
            lambda _a, b: self.scroll.verticalScrollBar().setValue(b))
        root.addWidget(self.scroll, 1)

        self.hero = self._hero()
        self.feed.insertWidget(0, self.hero)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(16, 6, 16, 8)
        bottom.addStretch(1)
        col = QVBoxLayout()
        self.composer = Composer()
        self.composer.setMaximumWidth(COLUMN)
        self.composer.send.connect(self.on_text)
        self.composer.image.connect(self.on_image)
        self.composer.images.connect(self.on_images)
        col.addWidget(self.composer)
        foot = label("Searches public blockchain data. Trades inside exchanges (Binance, Bybit) never reach the blockchain.",
                     "faint", wrap=True)
        foot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.addWidget(foot)
        w = QWidget()
        w.setLayout(col)
        w.setMaximumWidth(COLUMN)
        bottom.addWidget(w, 100)
        bottom.addStretch(1)
        root.addLayout(bottom)

    # ---------- приветствие
    def _hero(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 24, 0, 0)
        lay.setSpacing(10)
        t = label("What are we looking into?", "hero")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        s = label("A screenshot, hash, address or question — “who sold bitcoin in the last 15 minutes”. The money map appears "
                  "on the left, verified details here.",
                  "sub", wrap=True)
        s.setAlignment(Qt.AlignmentFlag.AlignCenter)
        s.setMaximumWidth(720)
        eb = label("INVESTIGATION", "eyebrow")
        eb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(eb)
        lay.addWidget(t)
        srow = QHBoxLayout()
        srow.addStretch(1)
        srow.addWidget(s, 100)
        srow.addStretch(1)
        lay.addLayout(srow)
        lay.addSpacing(18)
        row = QGridLayout()
        row.setSpacing(10)
        for k, (ic, title, sub, fn) in enumerate([
            ("image", "Trade screenshots", "drop one or many at once", self.composer_pick),
            ("hash", "Transaction hash", "paste 0x… in the field below", lambda: self.composer.edit.setFocus()),
            ("up", "Large trades", "coin + time → who bought or sold", self._whale_hint),
            ("wallet", "Wallet address", "see what it bought", lambda: self.composer.edit.setFocus()),
        ]):
            b = QPushButton()
            b.setObjectName("suggest")
            b.setMinimumHeight(104)
            b.setAccessibleName(f"{title}: {sub}")
            bl = QVBoxLayout(b)
            bl.setContentsMargins(14, 12, 14, 12)
            bl.setSpacing(4)
            ico = QLabel()
            ico.setPixmap(icons.pixmap(ic, theme.ACCENT, 20))
            for x in (ico, label(title, "suggestTitle"), label(sub, "suggestSub", wrap=True)):
                x.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                bl.addWidget(x)
            bl.addStretch(1)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(fn)
            row.addWidget(b, k // 2, k % 2)
        lay.addLayout(row)
        return w

    def _whale_hint(self):
        self.composer.edit.setPlainText(f"TSLA {datetime.now():%d.%m.%Y %H:%M}")
        self.composer.edit.setFocus()
        self.say("Type a coin or stock and a time — for example <b>PEPE 09.12.2026 21:15</b>, "
                 "<b>TSLA yesterday 18:00</b>, <b>ETH 14:30 UTC ±5 min</b> or <b>who sold bitcoin in the "
                 "last 15 minutes</b>. With the word “sold” I look for sellers, otherwise buyers. Times are in your "
                 "local time unless you add UTC.")

    def composer_pick(self):
        self.composer._pick()

    # ---------- перетаскивание
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasImage():
            e.acceptProposedAction()

    def dropEvent(self, e):
        md = e.mimeData()
        if md.hasUrls():
            files = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            if files:
                self.on_images(files)
                return
        if md.hasImage():
            self.on_image(save_clipboard_image(md.imageData()))

    # ---------- лента
    def _post(self, w: QWidget):
        if self.hero.isVisible():
            self.hero.hide()
        self.feed.insertWidget(self.feed.count() - 1, w)

    def say(self, text: str) -> BotMsg:
        m = BotMsg(text)
        self._post(m)
        return m

    def _title(self, t: str):
        self.titled.emit(self, t)

    def _key(self) -> str | None:
        k = self.db.get_setting("etherscan_key")
        if not k:
            self.say("Blockchain search needs an Etherscan key. Open <b>Settings</b> on the left and paste it.")
        return k or None

    def _run(self, msg: BotMsg, fn, done, title: str, failed=None):
        self.busy = True
        self.composer.set_busy(True)

        def ok(res):
            self.busy = False
            self.composer.set_busy(False)
            msg.set_status("")
            done(res)
            self._drain()

        def bad(err):
            self.busy = False
            self.composer.set_busy(False)
            msg.set_status("")
            msg.set_text(f"<span style='color:{theme.BAD}'>Didn't work.</span> {err.splitlines()[0] if err else ''}")
            if failed:
                failed(err)
            self._drain()

        self.win.run(fn, ok, title, on_fail=bad, on_progress=lambda i, n, t: msg.set_status(t))

    # ---------- входящие
    def on_image(self, path: str):
        self.on_images([path])

    # ---------- много скриншотов сразу
    def on_images(self, paths: list[str]):
        exts = (".png", ".jpg", ".jpeg", ".bmp", ".webp")
        paths = [p for p in paths if p.lower().endswith(exts)]
        if not paths:
            self.say("That isn't an image. Send screenshots as PNG, JPG, BMP or WEBP.")
            return
        if len(paths) == 1 and not self.busy and self.batch is None and not self.queue:
            return self.on_image_single(paths[0])
        self.queue.extend(paths)
        if self.batch is not None:
            self.batch["total"] += len(paths)
            self.batch["msg"].set_text(self._batch_head())
        elif not self.busy:
            self._drain()
        else:
            self.say(f"Got {len(paths)} more screenshot(s) — starting once the current search is done.")

    def on_image_single(self, path: str):
        self._post(UserMsg("", path))
        self._title("Screenshot " + datetime.now().strftime("%H:%M"))
        msg = self.say("Reading the screenshot…")
        force = self.db.get_setting("always_nova", "0") == "1"
        self._run(msg, lambda progress: finder.clues_from_image(path, progress, force),
                  lambda c: self._got_clues(msg, c), "Recognition")

    def _drain(self):
        """Запускает следующий скриншот из очереди, когда программа свободна."""
        if self.busy:
            return
        if self.batch is None and self.followups:
            return self.followups.pop(0)()
        if self.batch is None:
            if not self.queue:
                return
            if not self._key():
                self.queue.clear()
                return
            self.batch = {"rows": [], "total": len(self.queue), "done": 0, "msg": None}
            self._title(f"Screenshot batch · {datetime.now():%H:%M}")
            self.batch["msg"] = self.say(self._batch_head())
        if not self.queue:
            return self._batch_finish()
        self._batch_item(self.queue.pop(0))

    def _batch_head(self) -> str:
        b = self.batch
        return (f"Got <b>{b['total']}</b> screenshot(s). Processing them in turn — for each I'll show the account, "
                f"amount, time and 15-minute chart, then a summary table at the end. Done: {b['done']} of {b['total']}.")

    def _batch_item(self, path: str):
        b = self.batch
        n = b["done"] + 1
        name = os.path.basename(path)
        self._post(UserMsg(f"{n} of {b['total']} · {name}", path))
        msg = self.say(f"Screenshot {n} of {b['total']}: reading it and finding the buyer…")
        key = self.db.get_setting("etherscan_key")
        force = self.db.get_setting("always_nova", "0") == "1"
        tz_first = int(self.db.get_setting("tz_guess")) if self.db.get_setting("tz_guess") else None
        window = int(self.db.get_setting("window", "15"))
        tol = float(self.db.get_setting("tol", "1"))

        def job(progress):
            c = finder.clues_from_image(path, progress, force)
            if c.is_bonds or c.missing():
                return c, None
            f = finder.find(key, c, progress, window, tol, tz_first)
            finder.add_impact(key, f, progress)
            return c, f

        def done(res):
            c, f = res
            row = {"n": n, "file": name, "status": "", "addr": "", "amount": "", "token": "", "usd": None,
                   "time": "", "chain": "", "ch15": None, "bar": None, "chain_id": None}
            if c.is_bonds:
                row["status"] = "Bonds — no crypto account"
                msg.set_text("This is a table of bond trades — it isn't on-chain, so such a purchase has no account. "
                             "You can load it into Declarations.")
            elif f is None:
                miss = c.missing()
                row["status"] = "Missing: " + ", ".join(miss)
                msg.set_text((f"From the screenshot: <b>{c.describe()}</b>. " if c.describe() else "") +
                             f"Missing: <b>{', '.join(miss)}</b> — skipping this screenshot. "
                             "Send the missing data after the batch and I'll find the account.")
            else:
                self.show_found(msg, f)
                if f.matches:
                    m = f.matches[0]
                    twins = [x for x in f.matches if x.label == "Exact"] if not f.by_hash else []
                    row.update(status=(f"Several exact ({len(twins)})" if len(twins) > 1 else
                                       "By hash" if f.by_hash else f"{m.label} match"),
                               addr=m.t.receiver, amount=m.t.amount, token=m.t.token,
                               time=m.t.time.astimezone().strftime("%d.%m.%Y %H:%M:%S"), chain=f.chain.name, chain_id=f.chain.id)
                    im = f.impact or {}
                    row.update(usd=im.get("usd"), ch15=im.get("ch15"), bar=im.get("bar_change"))
                else:
                    row["status"] = "Not found"
            b["rows"].append(row)
            b["done"] += 1
            b["msg"].set_text(self._batch_head())

        def failed(err):
            b["rows"].append({"n": n, "file": name, "status": "Error: " + (err.splitlines()[0] if err else ""),
                              "addr": "", "amount": "", "token": "", "usd": None, "time": "", "chain": "",
                              "ch15": None, "bar": None, "chain_id": None})
            b["done"] += 1
            b["msg"].set_text(self._batch_head())

        self._run(msg, job, done, f"Screenshot {n} of {b['total']}", failed)

    def _batch_finish(self):
        b, self.batch = self.batch, None
        rows = b["rows"]
        found = [r for r in rows if r["addr"]]
        msg = self.say(f"Done: processed <b>{len(rows)}</b> screenshot(s), account found for <b>{len(found)}</b>. "
                       "Summary table below. Double-click a row to see what else that account bought.")
        t = make_table(["#", "File", "Result", "Buyer account", "Amount", "Token", "≈ $", "Time (yours)", "Network",
                        "After 15 min", "15-min candle"])
        pct = lambda v: f"{v:+.2f}%" if v is not None else ""  # noqa: E731
        for r in rows:
            i = t.rowCount()
            t.insertRow(i)
            vals = [item(r["n"], True), item(r["file"]), item(r["status"]),
                    item(r["addr"], data=(r["addr"], r["chain_id"]), mono=True),
                    item(finder.fmt(r["amount"]) if r["amount"] != "" else "", True), item(r["token"]),
                    item(finder.fmt(r["usd"]) if r["usd"] else "", True), item(r["time"]), item(r["chain"]),
                    item(pct(r["ch15"]), True), item(pct(r["bar"]), True)]
            for col, it in enumerate(vals):
                t.setItem(i, col, it)
        t.resizeColumnsToContents()
        t.setFixedHeight(min(460, 44 + 34 * len(rows)))

        def open_row(r, _c):
            it = t.item(r, 3)
            d = it.data(Qt.ItemDataRole.UserRole) if it else None
            if d and d[0]:
                self.show_wallet(d[0], d[1])

        t.cellDoubleClicked.connect(open_row)
        msg.add(t)
        self._title(f"Batch: found {len(found)} of {len(rows)}")
        acts = FlowLayout()
        acts.addWidget(button("Save table to Excel", "primary", lambda: self.win.export(t, "buyers")))
        if found:
            acts.addWidget(button("Copy all addresses", "", lambda: (
                copy("\n".join(dict.fromkeys(r["addr"] for r in found))), self.win.status("Addresses copied"))))
        acts.addStretch(1)
        w = QWidget()
        w.setLayout(acts)
        msg.add(w)
        self.context_text = "Screenshot batch results:\n" + "\n".join(
            f"{r['n']}. {r['file']}: {r['status']} {r['addr']} {r['amount']} {r['token']} {r['time']} {r['chain']}"
            for r in rows)

    def on_text(self, text: str):
        if self.busy:
            return
        self._post(UserMsg(text))
        c = finder.clues_from_text(text)
        rq = finder.whale_query(text) if not self.pending and not c.hash and not (c.amount or c.usd) else None
        if rq and rq.relative and (rq.ticker or c.address):
            if c.address and not rq.contract:
                rq.contract = c.address
            return self.show_whales(rq)
        if not self.pending and not c.hash and not (c.amount or c.usd) and c.when_local:
            q = rq or finder.whale_query(text)
            if c.address and not q.contract:
                q.contract = c.address          # адрес контракта токена + время
            if q.ticker or q.contract:
                return self.show_whales(q)
        if self.pending:
            self.pending.merge(c)
            c = self.pending
        if c.hash or (c.address and not (c.amount or c.usd)) or not c.missing() or self.pending:
            if c.address and not c.hash and not (c.amount or c.usd) and not self.pending:
                return self.show_wallet(c.address, c.chain_hint)
            msg = self.say("")
            return self._got_clues(msg, c)
        if c.amount or c.usd or c.when_local:
            self.pending = c
            msg = self.say("")
            return self._got_clues(msg, c)
        self.ask_ai(text)

    def _got_clues(self, msg: BotMsg, c: finder.Clues):
        if c.is_bonds:
            self.pending = None
            msg.set_text("This is a <b>table of bond trades</b> from a disclosure, not a crypto purchase.<br><br>"
                         "Bonds are bought through a broker — they never reach the blockchain, so such a purchase "
                         "has <b>no</b> crypto account to find. The buyer is named in the disclosure itself — "
                         "load the screenshot into <b>Declarations</b> on the left and I'll put all trades in a table.")
            return
        miss = c.missing()
        if miss == ["amount"]:
            q = finder.whale_query(c.ocr_text or "")
            q.ticker = q.ticker or c.symbol
            q.contract = q.contract or c.contract
            if q.when_local and (q.ticker or q.contract):
                self.pending = None
                msg.set_text("There is no amount on the screenshot — showing the largest buyers of this coin at that time.")
                return self.show_whales(q)
        if miss:
            self.pending = c
            seen = c.describe()
            msg.set_text((f"From the screenshot: <b>{seen}</b>.<br>" if seen else "") +
                         f"Missing: <b>{', '.join(miss)}</b>. Send it as a message, for example: "
                         f"<i>350 USDT 08.12.2026 21:03:47</i> — and I'll continue the search.")
            return
        self.pending = None
        key = self._key()
        if not key:
            return
        msg.set_text(f"I see: <b>{c.describe()}</b>. Looking for the buyer on-chain…"
                     + (" <span style='color:%s'>(some of the data was read by Nova AI)</span>" % theme.MUTED if c.used_nova else ""))
        tz_first = int(self.db.get_setting("tz_guess", "0")) if self.db.get_setting("tz_guess") else None

        window = int(self.db.get_setting("window", "15"))
        tol = float(self.db.get_setting("tol", "1"))

        def job(progress):
            f = finder.find(key, c, progress, window, tol, tz_first)
            finder.add_impact(key, f, progress)
            if f.matches:
                try:
                    f.buyer_contract = crypto.Explorer(key, f.chain.id).is_contract(f.matches[0].t.receiver)
                except crypto.ApiError:
                    f.buyer_contract = False
            return f

        self._run(msg, job, lambda f: self.show_found(msg, f), "Buyer search")

    # ---------- результат
    def show_found(self, msg: BotMsg, f: finder.Found):
        self.last_found = f
        if f.tz is not None:
            self.db.set_setting("tz_guess", str(f.tz))
        if not f.matches:
            msg.set_text("No matching buys found. Check the amount and time on the screenshot.")
            return
        m = f.matches[0]
        twins = [x for x in f.matches if x.label == "Exact"] if not f.by_hash else []
        if len(twins) > 1:
            msg.set_text(f"Found <b>{len(twins)} accounts</b> with exactly the same amount in the same minute — below is the closest "
                         "in time. To pick exactly, send the time with seconds or the transaction hash.")
        elif f.by_hash:
            msg.set_text("Found the transaction. Here is the buyer:")
        else:
            msg.set_text(f"Found the buyer — <b>{m.label.lower()} match</b> on amount and time.")
        loc_t = m.t.time.astimezone()
        usd0 = (f.impact or {}).get("usd")
        lines = [f"Account <b>{m.t.receiver}</b>",
                 f"bought <b>{finder.fmt(m.t.amount)} {m.t.token}</b>" + (f" (≈ ${finder.fmt(usd0)})" if usd0 else "") +
                 f" — <b>{loc_t:%d.%m.%Y %H:%M:%S}</b> your time ({ago(m.t.time)}), network {f.chain.name}.",
                 f"Match: <b>{m.label.lower()}</b>" + ("" if f.by_hash else f" (amount ±{m.amount_diff_pct:.3f}%, time {_delta(m.time_diff_s)})") + "."]
        if getattr(f, "buyer_contract", False):
            lines.append("This is a <b>contract</b> (a bot or smart wallet) — below I'll check who is behind it.")
        msg.add(summary_card(lines))
        msg.add(self._result_card(f))
        if f.impact:
            msg.add(self._impact_card(f))
        acts = FlowLayout()
        acts.setSpacing(8)
        acts.addWidget(button("What else this account bought →", "primary",
                              lambda: self.show_wallet(m.t.receiver, f.chain.id)))
        acts.addWidget(button("blockscan", "", lambda: open_url(crypto.blockscan_tx_url(m.t.hash)),
                              "Open the trade on blockscan.com"))
        if f.impact and f.impact.get("symbol"):
            acts.addWidget(button("TradingView", "", lambda: open_url(
                crypto.tradingview_url(f"{f.impact['symbol']}USDT").replace("interval=1", "interval=15"))))
        acts.addWidget(button("🔔 Watch", "", lambda: self.win.watch(m.t.receiver, f.chain.id)))
        if len(f.matches) > 1:
            acts.addWidget(button(f"Other candidates ({len(f.matches) - 1})", "", lambda: self._others(f)))
        acts.addStretch(1)
        w = QWidget()
        w.setLayout(acts)
        msg.add(w)
        self.context_text = self._summary_text(f)
        self._map_found(f, m)
        if getattr(f, "buyer_contract", False) and self.batch is None:
            self.followups.append(lambda: self.show_wallet(
                m.t.receiver, f.chain.id, "The buyer is a contract (a bot or smart wallet) — finding the owner."))
        self._title(f"{finder.fmt(m.t.amount)} {m.t.token} · {short(m.t.receiver)}")

    def _result_card(self, f: finder.Found) -> QFrame:
        m = f.matches[0]
        c, L = card("result")
        top = QHBoxLayout()
        top.addWidget(label("Buyer account", "statLabel"))
        top.addStretch(1)
        badge = label(f"{m.label} match", "badgeGood" if m.label in ("Exact", "High") else "badgeWarn")
        top.addWidget(badge)
        L.addLayout(top)
        row = QHBoxLayout()
        addr = label(m.t.receiver, "bigAddr")
        addr.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(addr)
        cp = button("Copy", "", lambda: (copy(m.t.receiver), self.win.status("Address copied")))
        row.addWidget(cp)
        row.addStretch(1)
        L.addLayout(row)
        local = m.t.time.astimezone()
        usd = f.impact.get("usd") if f.impact else None
        facts = [
            ("Buy amount", f"{finder.fmt(m.t.amount)} {m.t.token}"),
            ("In USD", f"≈ ${finder.fmt(usd)}" if usd else "—"),
            ("Buy time (yours)", local.strftime("%d.%m.%Y  %H:%M:%S") + f"  ({ago(m.t.time)})"),
            ("Same in UTC", m.t.time.strftime("%d.%m.%Y  %H:%M:%S")),
            ("Network", f.chain.name),
            ("Tokens came from", short(m.t.sender)),
        ]
        if f.initiator and f.initiator.lower() != m.t.receiver.lower():
            facts.append(("Signed by", short(f.initiator)))
        if not f.by_hash:
            facts.append(("Accuracy", f"amount ±{m.amount_diff_pct:.3f}%, time {_delta(m.time_diff_s)}"))
        g = QGridLayout()
        g.setHorizontalSpacing(24)
        g.setVerticalSpacing(8)
        for i, (k, v) in enumerate(facts):
            r, col = divmod(i, 2)
            box = QVBoxLayout()
            box.setSpacing(0)
            box.addWidget(label(k, "statLabel"))
            val = label(v, "factValue")
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            box.addWidget(val)
            g.addLayout(box, r, col)
        L.addLayout(g)
        if f.note:
            L.addWidget(label(f.note, "faint", wrap=True))
        return c

    def _impact_card(self, f: finder.Found) -> QFrame:
        im = f.impact
        c, L = card()
        if im.get("kind") != "asset":
            L.addWidget(label("Price impact", "section"))
            L.addWidget(label(im.get("text", ""), "hint", wrap=True))
            return c
        m = f.matches[0]
        head = FlowLayout()
        head.addWidget(label(f"{im['symbol']} price around the buy · 15-minute chart", "section"))
        head.addWidget(label(im["source"], "faint"))
        L.addLayout(head)
        tiles = QGridLayout()
        tiles.setSpacing(10)

        def pct(v):
            if v is None:
                return "waiting…", theme.FAINT
            return f"{v:+.2f}%", theme.GOOD if v > 0 else theme.BAD if v < 0 else theme.MUTED

        items = [("Price before the buy", f"${finder.fmt(im['price_before'])}" if im.get("price_before") else "—", None)]
        if im.get("implied_price"):
            items.append(("Buy price", f"${finder.fmt(im['implied_price'])}", None))
        else:
            items.append(("Buy amount (at market)", f"≈ ${finder.fmt(im['usd'])}" if im.get("usd") else "—", None))
        for name, key in (("After 15 minutes", "ch15"), ("After 1 hour", "ch60"),
                          ("Max rise in 15 min", "max_up15"), ("Max drop in 15 min", "max_down15")):
            items.append((name,) + pct(im.get(key)))
        for i, (name, val, color) in enumerate(items):
            fr = QFrame()
            fr.setObjectName("stat")
            v = QVBoxLayout(fr)
            v.setContentsMargins(12, 8, 12, 8)
            v.setSpacing(0)
            vl = label(val, "tileValue")
            if color:
                vl.setStyleSheet(f"color: {color};")
            v.addWidget(vl)
            v.addWidget(label(name, "statLabel"))
            tiles.addWidget(fr, i // 3, i % 3)
        L.addLayout(tiles)
        if im.get("candles15"):
            L.addWidget(chart_view(im["candles15"], m.t.time, im.get("implied_price"),
                                   f"{im['symbol']} · 15-minute candles · UTC"))
        bar = im.get("bar")
        if bar is not None and im.get("bar_change") is not None:
            L.addWidget(label(f"The 15-minute candle with the buy ({bar.time:%H:%M}–{(bar.time + timedelta(minutes=15)):%H:%M} UTC): "
                              f"{im['bar_change']:+.2f}% open to close. The blue line is the moment of the buy, "
                              "the yellow line is the buy price.", "faint", wrap=True))
        L.addWidget(label("Note: a single buy rarely moves the price of a large token — the chart shows the market at that "
                          "moment; it doesn't prove this particular trade moved it.", "faint", wrap=True))
        return c

    # ---------- крупные покупки: монета/акция + время → кошельки
    def show_whales(self, q: finder.WhaleQuery):
        key = self._key()
        if not key:
            return
        tzl = f"UTC{q.tz:+d}" if q.tz else "UTC"
        what = "sells" if q.side == "sell" else "buys"
        when = (f"in the <b>{q.relative}</b> (until {datetime.now():%H:%M} your time)" if q.relative else
                f"around <b>{q.when_local:%d.%m.%Y %H:%M}</b> ({tzl}, window ±{q.window_min} min)")
        msg = self.say(f"Looking for the largest {what} <b>{q.ticker or short(q.contract)}</b> {when}…")
        self._title(f"{'📉' if q.side == 'sell' else '🐋'} {q.ticker or short(q.contract)} · {q.when_local:%d.%m %H:%M}")
        if (q.ticker or "").upper() in ("БИТКОИН", "BITCOIN", "BTC", "БИТОК"):
            self.followups.append(lambda: self.show_btc(q))         # затем — сама сеть Bitcoin
        self._run(msg, lambda progress: finder.find_whales(key, q, progress),
                  lambda r: self._whales_done(msg, r), f"Large {what}")

    def show_btc(self, q: finder.WhaleQuery):
        when = q.when_local - timedelta(hours=q.tz)
        when = when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when.astimezone(timezone.utc)
        msg = self.say("Now the <b>Bitcoin</b> network itself (mempool.space): looking for the largest BTC transfers in that time…")
        self._run(msg, lambda progress: btc.btc_whales(when, q.window_min, progress),
                  lambda r: self._btc_done(msg, r, q), "Bitcoin")

    def _btc_done(self, msg: BotMsg, r, q: finder.WhaleQuery):
        if not r.blocks:
            msg.set_text("No new Bitcoin blocks in that time (a block comes about every 10 minutes) — "
                         "so there are no confirmed transfers yet. Try a wider window.")
            return
        bl = ", ".join(f"{h} ({t.astimezone():%H:%M})" for h, t, _ in r.blocks)
        msg.set_text(f"<b>Bitcoin</b> network: blocks {bl}. Checked {r.checked} largest transactions."
                     + (f" {r.skipped_blocks} more blocks not checked — narrow the window." if r.skipped_blocks else "")
                     + f"<br><span style='color:{theme.MUTED}'>These are <b>transfers</b>, not sales: the blockchain doesn't show who "
                       "sold on an exchange. mempool.space doesn't label exchange addresses — the Type "
                       "comes from the shape of the transaction. Change sent back to own addresses isn't counted.</span>")
        if not r.moves:
            return
        self._map_btc(r)
        m0 = r.moves[0]
        lines = [f"Largest transfer: <b>{finder.fmt(m0.moved)} BTC</b>"
                 + (f" (≈ ${finder.fmt(m0.usd)})" if m0.usd else "")
                 + f" — <b>{m0.time.astimezone():%d.%m.%Y %H:%M}</b> your time (block time).",
                 f"Type: {m0.kind.lower()}. Recipient: <b>{m0.receivers[0][0] if m0.receivers else '—'}</b>.",
                 f"Transfers over 10 BTC: {sum(1 for m in r.moves if m.moved >= 10)} of {len(r.moves)} shown."]
        msg.add(summary_card(lines))
        t = make_table(["#", "BTC", "$", "Type", "Time (yours)", "Block", "Main recipient", "Sender",
                        "Inputs/outputs", "Transaction"])
        for i, m in enumerate(r.moves):
            t.insertRow(i)
            for col, it in enumerate([item(i + 1, True), item(finder.fmt(m.moved), True),
                                      item(finder.fmt(m.usd) if m.usd else "", True), item(m.kind),
                                      item(m.time.astimezone().strftime("%d.%m %H:%M")), item(m.height, True),
                                      item(m.receivers[0][0] if m.receivers else "", mono=True),
                                      item(m.senders[0] if m.senders else "", mono=True),
                                      item(f"{m.n_in} / {m.n_out}"), item(m.txid, data=m.txid, mono=True)]):
                t.setItem(i, col, it)
        t.resizeColumnsToContents()
        t.setFixedHeight(min(460, 44 + 34 * len(r.moves)))
        t.cellDoubleClicked.connect(lambda rr, _c: open_url(f"https://mempool.space/tx/{r.moves[rr].txid}"))
        msg.add(fold(f"Largest BTC transfers ({len(r.moves)}) — double-click to open the transaction on mempool.space",
                     t, True))
        self.context_text += ("\n\nBitcoin network, largest transfers:\n" + "\n".join(
            f"{m.txid} {finder.fmt(m.moved)} BTC {m.kind} {m.time:%H:%M} UTC" for m in r.moves))

    def _whales_done(self, msg: BotMsg, r: finder.WhaleResult):
        tok, tz = r.token, r.tz
        loc = lambda d: d + timedelta(hours=tz)  # noqa: E731 — время в поясе запроса
        tzl = f"UTC{tz:+d}" if tz else "UTC"
        ch = crypto.chain_by_id(tok.chain_id)
        a, b = r.when_utc - timedelta(minutes=r.window_min), r.when_utc + timedelta(minutes=r.window_min)
        S_ = r.side == "sell"
        W = (lambda buy, sell: sell if S_ else buy)  # noqa: E731 — слова для покупателей / продавцов
        head = (f"Largest {W('buyers', 'sellers')} <b>{tok.symbol}</b> ({tok.name or tok.symbol}, network {ch.name}) "
                f"from {loc(a):%H:%M} to {loc(b):%H:%M} {tzl}. Scanned <b>{r.total_transfers}</b> transfers, "
                f"checked the {r.checked} largest trades.")
        if tok.symbol.upper() in ("WBTC", "CBBTC", "TBTC"):
            head += ("<br><span style='color:%s'>This is bitcoin on Ethereum, not the Bitcoin chain itself "
                     "(token %s, 1 token = 1 BTC). Buys and sells on exchanges (Binance, Bybit…) never reach the blockchain."
                     "</span>" % (theme.MUTED, tok.symbol))
        if tok.is_stock:
            head += ("<br><span style='color:%s'>This is a tokenized stock: 1 token ≈ 1 share. Purchases on a regular "
                     "exchange (through a broker) aren't public — only on-chain token buys are visible.</span>" % theme.MUTED)
        if r.truncated:
            head += "<br><span style='color:%s'>Too many transfers — only some were scanned; narrow the window (±5 min).</span>" % theme.WARN
        if not r.whales:
            msg.set_text(head + f"<br><br>{W('Buys', 'Sells')} found at that time. Try "
                         "another time or a wider window (for example ±30 min).")
            return
        msg.set_text(head)
        self._map_whales(r)
        w0 = r.whales[0]
        real = [w for w in r.whales if w.kind.startswith(W("Buy", "Sell"))]
        botn = sum(1 for w in real if "smart" in w.kind)
        botn += sum(1 for w in r.whales if "Bot" in w.kind)
        lines = [f"Largest {W('buy', 'sell')}: <b>{w0.wallet}</b>",
                 f"{W('bought', 'sold')} <b>{finder.fmt(w0.amount)} {tok.symbol}</b> " +
                 (f"{W('for', 'and got')} <b>{w0.paid}</b>" if w0.paid else (f"(≈ ${finder.fmt(w0.usd)} at DEX price)" if w0.usd else "")) +
                 f" — <b>{w0.first.astimezone():%d.%m.%Y %H:%M:%S}</b> your time.",
                 f"{'This is a bot/contract.' if ('Bot' in w0.kind or 'smart' in w0.kind) else 'Type: ' + w0.kind.lower() + '.'}"
                 + (f" {W('Sold', 'Bought')} in the same window: {finder.fmt(w0.sold)} {tok.symbol}." if w0.sold else ""),
                 f"Total {W('buyers', 'sellers')} in the window: {len(real)}" + (f", bot- or contract-like: {botn}" if botn else "") + "."]
        msg.add(summary_card(lines))
        c, L = card("result")
        top = QHBoxLayout()
        top.addWidget(label(W("Largest buyer", "Largest seller"), "statLabel"))
        top.addStretch(1)
        top.addWidget(label(w0.kind, "badgeGood" if w0.kind.startswith(W("Buy", "Sell")) else "badgeWarn"))
        L.addLayout(top)
        row = QHBoxLayout()
        addr = label(w0.wallet, "bigAddr")
        addr.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(addr)
        row.addWidget(button("Copy", "", lambda: (copy(w0.wallet), self.win.status("Address copied"))))
        row.addStretch(1)
        L.addLayout(row)
        facts = [(W("Largest buy", "Largest sell"), f"{finder.fmt(w0.amount)} {tok.symbol}"),
                 ("In USD", (f"${finder.fmt(w0.usd)} — exact, {W('paid', 'got')} {w0.paid}" if w0.paid else
                                 f"≈ ${finder.fmt(w0.usd)} (at DEX price)") if w0.usd else "—"),
                 (W("Buy time (yours)", "Sell time (yours)"), w0.first.astimezone().strftime("%d.%m.%Y  %H:%M:%S") + f"  ({ago(w0.first)})"),
                 ("Same in UTC", w0.first.strftime("%d.%m.%Y  %H:%M:%S")),
                 (W("Total bought in window", "Total sold in window"),
                  f"{finder.fmt(w0.total)} {tok.symbol} ({w0.count} {W('buys', 'sells')})"),
                 (W("Sold in the same window", "Bought in the same window"), f"{finder.fmt(w0.sold)} {tok.symbol}" + (" — looks like a bot/market maker"
                                                                                 if w0.sold > w0.total * 0.5 else "")
                  if w0.sold else "nothing"),
                 ("Network", ch.name), ("Trade hash", short(w0.tx))]
        if w0.signer and w0.signer != w0.wallet:
            facts.append(("Signed by", short(w0.signer)))
        g = QGridLayout()
        g.setHorizontalSpacing(24)
        g.setVerticalSpacing(8)
        for i, (k, v) in enumerate(facts):
            box = QVBoxLayout()
            box.setSpacing(0)
            box.addWidget(label(k, "statLabel"))
            val = label(v, "factValue")
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            box.addWidget(val)
            g.addLayout(box, i // 2, i % 2)
        L.addLayout(g)
        acts0 = FlowLayout()
        acts0.addWidget(button("What else this wallet bought →", "primary", lambda: self.show_wallet(w0.wallet, tok.chain_id)))
        acts0.addWidget(button("Trade on blockscan", "", lambda: open_url(crypto.blockscan_tx_url(w0.tx))))
        acts0.addWidget(button("🔔 Watch", "", lambda: self.win.watch(w0.wallet, tok.chain_id)))
        acts0.addStretch(1)
        L.addLayout(acts0)
        msg.add(c)
        if r.candles15:
            cc, CL = card("card")
            CL.addWidget(label(f"{tok.symbol} · 15-minute chart ({r.source}). The blue line is the requested time.", "section"))
            CL.addWidget(chart_view(r.candles15, r.when_utc, None, f"{tok.symbol} · 15-minute candles · UTC"))
            msg.add(cc)
        t = make_table(["#", "Wallet", "Type", W("Largest buy", "Largest sell"), "$",
                        W("Payment", "Received"), "Time (yours)", "How long ago", W("Total bought", "Total sold"),
                        W("Buys", "Sells"), W("Sold in window", "Bought in window")])
        for i, w in enumerate(r.whales):
            t.insertRow(i)
            for col, it in enumerate([item(i + 1, True), item(w.wallet, data=w.wallet, mono=True), item(w.kind),
                                      item(finder.fmt(w.amount), True), item(finder.fmt(w.usd) if w.usd else "", True),
                                      item(w.paid or ("≈ at DEX price" if w.usd else "")),
                                      item(w.first.astimezone().strftime("%d.%m %H:%M:%S")), item(ago(w.first)),
                                      item(finder.fmt(w.total), True), item(w.count, True),
                                      item(finder.fmt(w.sold) if w.sold else "—", True)]):
                if col == 2 and w.kind.startswith(("Buy", "Sell")):
                    it.setForeground(QColor(theme.GOOD if w.kind.startswith("Buy") else theme.BAD))
                t.setItem(i, col, it)
        t.resizeColumnsToContents()
        t.setFixedHeight(min(460, 44 + 34 * len(r.whales)))
        t.cellDoubleClicked.connect(lambda rr, _c: self.show_wallet(t.item(rr, 1).text(), tok.chain_id))
        msg.add(fold(f"All {W('buyers', 'sellers')} ({len(r.whales)}) — double-click a row to open the account",
                     t, True))
        msg.add(label(W("What Type means: DEX — a buy directly on-chain (no exchange). Aggregator — through a service "
                        "that finds the best price (1inch and similar). Smart wallet / bot — a program buys, not "
                        "a person by hand. Mint — bought from the token issuer itself.",
                        "What Type means: DEX — a sell directly on-chain (no exchange). Aggregator — through a service "
                        "that finds the best price. Redemption — the token went back to the issuer. Transfer — tokens went to another "
                        "address (often an exchange before selling); the sale itself is then not visible."), "faint", wrap=True))
        acts = FlowLayout()
        acts.addWidget(button("Save to Excel", "", lambda: self.win.export(t, f"{W('buyers', 'sellers')}_{tok.symbol}")))
        acts.addWidget(button("Copy all addresses", "", lambda: (
            copy("\n".join(w.wallet for w in r.whales)), self.win.status("Addresses copied"))))
        acts.addWidget(button("🧠 Which are smart", "", lambda: self.win.edge.score_many(
            [w.wallet for w in r.whales], tok.chain_id), tip="Check past trades: do they buy before a rise"))
        acts.addWidget(button("🔗 Links between them", "", lambda: self.win.edge.run_links(
            [w.wallet for w in r.whales], tok.chain_id), tip="Is one owner behind several wallets"))
        sym = tok.binance or tok.symbol.upper()
        if not tok.is_stock:
            acts.addWidget(button("TradingView", "", lambda: open_url(
                crypto.tradingview_url(f"{sym}USDT").replace("interval=1", "interval=15"))))
        acts.addStretch(1)
        w2 = QWidget()
        w2.setLayout(acts)
        msg.add(w2)
        bots = [w for w in r.whales[:3] if ("smart" in w.kind or "Bot" in w.kind)]
        for w in bots:
            self.followups.append(lambda w=w: self.show_wallet(
                w.wallet, tok.chain_id, f"{W('Buyer', 'Seller')} <b>{short(w.wallet)}</b> looks like a bot/contract — finding the owner."))
        self.context_text = (f"Largest {W('buyers', 'sellers')} {tok.symbol} ({tok.name}) {loc(a):%d.%m.%Y %H:%M}–{loc(b):%H:%M} {tzl}:\n"
                             + "\n".join(f"{i + 1}. {w.wallet} {w.kind} {finder.fmt(w.amount)} {tok.symbol} "
                                         f"≈${finder.fmt(w.usd) if w.usd else '?'} at {w.first:%H:%M:%S} UTC, total {finder.fmt(w.total)}, {W('sold', 'bought')} {finder.fmt(w.sold)}"
                                         for i, w in enumerate(r.whales)))

    def _others(self, f: finder.Found):
        msg = self.say(f"All matching candidates ({len(f.matches)}):")
        t = make_table(["Match", "Account", "Amount", "Time (yours)", "Difference"])
        t.setRowCount(len(f.matches))
        for r, m in enumerate(f.matches):
            t.setItem(r, 0, item(m.label))
            t.setItem(r, 1, item(m.t.receiver, mono=True))
            t.setItem(r, 2, item(f"{finder.fmt(m.t.amount)} {m.t.token}", right=True))
            t.setItem(r, 3, item(m.t.time.astimezone().strftime("%d.%m.%Y %H:%M:%S")))
            t.setItem(r, 4, item(_delta(m.time_diff_s)))
        for c_, w in enumerate((110, 380, 150, 150)):
            t.setColumnWidth(c_, w)
        t.setFixedHeight(min(360, 40 + 34 * len(f.matches)))
        t.cellDoubleClicked.connect(lambda r, _c: self.show_wallet(f.matches[r].t.receiver, f.chain.id))
        msg.add(t)
        msg.add(label("Double-click a row to see this account's buys.", "faint"))

    # ---------- кошелёк
    # ---------- карта денег
    def _map_done(self, focus: str):
        self.map.relax()
        self.map.select(focus)

    def _map_found(self, f: finder.Found, m):
        ch, buyer, src = f.chain.id, m.t.receiver.lower(), m.t.sender.lower()
        self.map.node(mapview.NodeData(buyer, short(buyer), "contract" if getattr(f, "buyer_contract", False) else "wallet",
                                       f"buyer · {m.t.time.astimezone():%d.%m %H:%M:%S}", ch, root=True))
        self.map.node(mapview.NodeData(src, short(src), "wallet", "token sender", ch), near=buyer)
        self.map.edge(src, buyer, f"{finder.fmt(m.t.amount)} {m.t.token}", "buy")
        self._map_done(buyer)

    def _map_wallet(self, res: dict):
        a, ch = res["address"].lower(), res["chain"].id
        tr, hd = res.get("owner"), res.get("holdings")
        sub = f"holds ≈ ${finder.fmt(hd[2])}" if hd else ("contract" if tr and tr.is_contract else "wallet")
        self.map.node(mapview.NodeData(a, (tr.tag if tr and tr.tag else short(a)),
                                       "contract" if tr and tr.is_contract else "wallet", sub, ch,
                                       root=not self.map.nodes))
        self.map.mark_loaded(a)
        if tr:
            exch = {addr.lower(): tag for tag, addr, _via in tr.exchanges}
            for n in tr.nodes[:16]:
                x = n.address.lower()
                kind = "exchange" if x in exch else ("contract" if n.contract else "wallet")
                parent = (n.parent or a).lower() if n.role.startswith("funded") else a
                if parent not in self.map.nodes:
                    self.map.node(mapview.NodeData(parent, short(parent), "wallet", "", ch), near=a)
                self.map.node(mapview.NodeData(x, exch.get(x) or n.tag or short(x), kind,
                                               n.role.split(" (")[0][:40], ch), near=parent)
                if n.role.startswith("funded"):
                    self.map.edge(x, parent, n.amount or "funded", "fund")
                else:
                    self.map.edge(x, a, n.role.split(" (")[0][:28], "link")
            for tag, addr, via in tr.exchanges[:6]:
                x, v = addr.lower(), via.lower()
                if v not in self.map.nodes:
                    self.map.node(mapview.NodeData(v, short(v), "wallet", "", ch), near=a)
                self.map.node(mapview.NodeData(x, tag, "exchange", "exchange · explorer label", ch), near=v)
                self.map.edge(x, v, "funded", "fund")
        if hd:
            for h in sorted((h for h in hd[0] if h.value), key=lambda h: -h.value)[:4]:
                k = f"tok:{ch}:{h.contract.lower()}"
                self.map.node(mapview.NodeData(k, h.symbol, "token", f"${finder.fmt(h.value)} in wallet", ch,
                                               extra={"contract": h.contract}), near=a)
                self.map.edge(a, k, "holds", "hold")
        self._map_done(a)

    def _map_whales(self, r: finder.WhaleResult):
        tok = r.token
        k = f"tok:{tok.chain_id}:{(tok.contract or tok.symbol).lower()}"
        sell = r.side == "sell"
        self.map.node(mapview.NodeData(k, tok.symbol, "token", ("sellers" if sell else "buyers") +
                                       f" · {r.when_utc.astimezone():%H:%M} ±{r.window_min} min", tok.chain_id,
                                       root=not self.map.nodes, extra={"contract": tok.contract}))
        for w in r.whales[:8]:
            x = w.wallet.lower()
            self.map.node(mapview.NodeData(x, short(x), "wallet", w.kind.lower()[:40], tok.chain_id), near=k)
            amt = f"{finder.fmt(w.amount)} {tok.symbol}" + (f" · ${finder.fmt(w.usd)}" if w.usd else "")
            if sell:
                self.map.edge(x, k, amt, "sell")
            else:
                self.map.edge(k, x, amt, "buy")
        self._map_done(k)

    def _map_btc(self, r):
        root = "btc:net"
        self.map.node(mapview.NodeData(root, "Bitcoin", "btc", "largest transfers", None, root=not self.map.nodes))
        for m in r.moves[:5]:
            src = m.senders[0] if m.senders else ""
            dst = m.receivers[0][0] if m.receivers else ""
            if not src or not dst:
                continue
            self.map.node(mapview.NodeData(src, src[:8] + "…" + src[-4:], "btc", "sender", None,
                                           extra={"btc": True}), near=root)
            self.map.node(mapview.NodeData(dst, dst[:8] + "…" + dst[-4:], "btc", m.kind.lower()[:40], None,
                                           extra={"btc": True}), near=src)
            self.map.edge(root, src, "", "link")
            self.map.edge(src, dst, f"{finder.fmt(m.moved)} BTC", "fund")
        self._map_done(root)

    def _map_click(self, d):
        if d.extra.get("btc"):
            open_url(f"https://mempool.space/address/{d.id}")
            return
        if d.kind == "exchange":
            self.win.status(f"{d.title} is an exchange address. There's no point expanding it: thousands of customers pass through it.")
            return
        if d.kind in ("wallet", "contract") and d.id.startswith("0x"):
            n = self.map.nodes.get(d.id.lower())
            if n and n.loaded:
                self.win.status(f"{short(d.id)} is already expanded — details are in the right column.")
                return
            if self.busy:
                self.win.status("Wait — a search is running; expand this wallet afterwards.")
                return
            self.show_wallet(d.id, d.chain_id)
            return
        if d.kind == "token" and d.extra.get("contract"):
            self.win.status(f"Coin {d.title}: contract {d.extra['contract']}")

    def show_wallet(self, address: str, chain_id: int | None = None, why: str = ""):
        key = self._key()
        if not key:
            return
        if not why:
            self._title(f"👛 {short(address)}")
        msg = self.say((why + " " if why else "") + f"Checking account <b>{short(address)}</b>: who is behind it, "
                       "what it holds and its recent trades…")
        chains = finder.chains_order(chain_id or 1)

        def job(progress):
            last_err = None
            for ch in chains:
                progress(0, 0, f"Loading history on {ch.name}…")
                try:
                    res = crypto.Explorer(key, ch.id).wallet_activity(address, max_rows=10000)
                except crypto.ApiError as e:
                    last_err = e
                    continue
                if res["transfers"]:
                    res["chain"] = ch
                    ex = crypto.Explorer(key, ch.id)
                    try:
                        res["holdings"] = owner.holdings(ex, ch.id, address, res["transfers"], progress)
                    except (crypto.ApiError, OSError, ValueError) as e:
                        res["holdings_err"] = str(e)
                    try:
                        res["owner"] = owner.trace_owner(ex, ch.id, address, progress)
                    except (crypto.ApiError, OSError, ValueError) as e:
                        res["owner_err"] = str(e)
                    return res
            raise crypto.ApiError(f"This address has no token transfers on the available networks. {last_err or ''}")

        self._run(msg, job, lambda r: self._wallet_done(msg, r), "Wallet")

    def _wallet_done(self, msg: BotMsg, res: dict):
        a, ch, trs = res["address"], res["chain"], res["transfers"]
        self._map_wallet(res)
        inc = [t for t in trs if t.receiver.lower() == a]
        first = trs[-1].time if trs else None
        msg.set_text(f"Account <b>{a}</b> on {ch.name}:")
        tr, hd = res.get("owner"), res.get("holdings")
        lines = []
        if tr:
            lines.append(("This is a <b>contract</b>" + (f" «{tr.contract_name}»" if tr.contract_name else "") if tr.is_contract
                          else "This is a <b>regular wallet</b>") + (" · behaves like a bot" if tr.bot_like else "") +
                         (f" · Etherscan label: <b>{tr.tag}</b>" if tr.tag else "") + ".")
            lines.append(tr.note)
        if hd:
            stocks = sum(h.value for h in hd[0] if h.kind.startswith("Stock") and h.value)
            lines.append(f"Holds now ≈ <b>${finder.fmt(hd[2])}</b>" +
                         (f", of which tokenized stocks ≈ ${finder.fmt(stocks)}" if stocks else "") + ".")
        if trs:
            last = [t for t in trs if t.hash == trs[0].hash]      # вся последняя транзакция целиком
            net: dict[str, float] = {}
            for t in last:
                d = t.amount if t.receiver.lower() == a else -t.amount if t.sender.lower() == a else 0.0
                net[t.token] = net.get(t.token, 0.0) + d
            got = ", ".join(f"{finder.fmt(v)} {k}" for k, v in net.items() if v > 0)
            gave = ", ".join(f"{finder.fmt(-v)} {k}" for k, v in net.items() if v < 0)
            what = (f"received {got}" if got else "") + (", " if got and gave else "") + (f"gave {gave}" if gave else "")
            lines.append(f"Last transaction ({trs[0].time.astimezone():%d.%m.%Y %H:%M:%S}, {ago(trs[0].time)}): "
                         f"{what or 'transfers with no balance change'}.")
        if lines:
            msg.add(summary_card(lines))
        if res.get("owner"):
            msg.add(self._owner_card(res["owner"]))
        elif res.get("owner_err"):
            msg.add(label("Couldn't trace the owner: " + res["owner_err"], "hint", wrap=True))
        if res.get("holdings"):
            msg.add(self._holdings_card(*res["holdings"]))
        elif res.get("holdings_err"):
            msg.add(label("Couldn't get balances: " + res["holdings_err"], "hint", wrap=True))
        tiles = QHBoxLayout()
        for name, val in (("buys / receipts", str(len(inc))), ("sells / sends", str(len(trs) - len(inc))),
                          ("last activity", ago(trs[0].time) if trs else "—"),
                          ("earliest in sample", ago(first) if first else "—")):
            fr = QFrame()
            fr.setObjectName("stat")
            v = QVBoxLayout(fr)
            v.setContentsMargins(12, 8, 12, 8)
            v.addWidget(label(val, "tileValue"))
            v.addWidget(label(name, "statLabel"))
            tiles.addWidget(fr, 1)
        w = QWidget()
        w.setLayout(tiles)
        msg.add(w)
        top = res["top_received"][:8]
        if top:
            msg.add(label("Most frequent buys: " + ", ".join(
                f"<b>{s['token']}</b> ×{s['count']} (total {finder.fmt(s['amount'])}, last {ago(s['last'])})"
                for s in top), "hint", wrap=True))
        t: QTableWidget = make_table(["When (your time)", "How long ago", "Action", "Token", "Amount", "Counterparty"])
        rows = trs[:60]
        t.setRowCount(len(rows))
        for r, x in enumerate(rows):
            incoming = x.receiver.lower() == a
            t.setItem(r, 0, item(x.time.astimezone().strftime("%d.%m.%Y %H:%M:%S")))
            t.setItem(r, 1, item(ago(x.time)))
            t.setItem(r, 2, item("⬇ bought / received" if incoming else "⬆ sold / sent"))
            t.setItem(r, 3, item(x.token))
            t.setItem(r, 4, item(f"{finder.fmt(x.amount)}", right=True))
            t.setItem(r, 5, item(short(x.sender if incoming else x.receiver), mono=True))
        for c_, wd in enumerate((170, 100, 160, 80, 140)):
            t.setColumnWidth(c_, wd)
        t.setFixedHeight(min(420, 40 + 34 * len(rows)))
        t.cellDoubleClicked.connect(lambda r, _c: open_url(crypto.blockscan_tx_url(rows[r].hash)))
        msg.add(fold(f"Recent transactions ({len(rows)}) — double-click to open the trade", t, True))
        acts = FlowLayout()
        acts.addWidget(button("Full history and export →", "primary", lambda: self.win.open_wallet(a, ch.id)))
        acts.addWidget(button("blockscan", "", lambda: open_url(crypto.blockscan_address_url(a))))
        acts.addWidget(button("🔔 Watch", "", lambda: self.win.watch(a, ch.id),
                              tip="Alert me when it buys or sells"))
        acts.addWidget(button("🧠 Is it smart", "", lambda: self.win.edge.score_many([a], ch.id),
                              tip="What the price did 24 h after its past buys"))
        acts.addWidget(button("🔗 Linked wallets", "", lambda: self.win.edge.run_links([a], ch.id),
                              tip="Other wallets likely owned by the same person"))
        acts.addStretch(1)
        w2 = QWidget()
        w2.setLayout(acts)
        msg.add(w2)
        self.context_text += "\n\nWallet history " + a + ":\n" + "\n".join(
            f"{x.time:%Y-%m-%d %H:%M} {'bought' if x.receiver.lower() == a else 'sold'} {finder.fmt(x.amount)} {x.token}"
            for x in rows)

    # ---------- кто стоит за аккаунтом
    def _owner_card(self, tr) -> QFrame:
        c, L = card("result")
        top = QHBoxLayout()
        top.addWidget(label("Who is behind the account", "section"))
        top.addStretch(1)
        kind = ("Contract" + (f" «{tr.contract_name}»" if tr.contract_name else "")) if tr.is_contract else "Regular wallet"
        if tr.bot_like:
            kind += " · looks like a bot"
        top.addWidget(label(kind, "badgeWarn" if (tr.is_contract or tr.bot_like) else "badgeGood"))
        L.addLayout(top)
        if tr.tag:
            L.addWidget(label(f"Official explorer label: <b>{tr.tag}</b>", "botText", wrap=True))
        L.addWidget(label(f"<b>{tr.note}</b>", "botText", wrap=True))
        for tag, addr, via in tr.exchanges:
            L.addWidget(label(f"• Exchange <b>{tag}</b> ({short(addr)}) funded {short(via)}", "botText", wrap=True))
        keys = [n for n in tr.nodes if not n.role.startswith("funded")]
        if keys:
            L.addWidget(label("Key addresses:", "statLabel"))
            for n in keys:
                row = QHBoxLayout()
                txt = label(f"{n.role}: <b>{n.address}</b>" + (f" — {n.tag}" if n.tag else "") +
                            (f" · {n.txs} transactions" if n.txs else "") +
                            (f" · {n.when.astimezone():%d.%m.%Y}" if n.when else ""), "botText", wrap=True)
                txt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                row.addWidget(txt, 1)
                row.addWidget(button("Open", "", lambda _=False, x=n.address: self.show_wallet(x, tr.chain_id)))
                L.addLayout(row)
        for root, k in tr.common_roots[:2]:
            L.addWidget(label(f"Shared source of funds: <b>{root}</b> — leads to {k} key addresses (one group).",
                              "botText", wrap=True))
        chain = [n for n in tr.nodes if n.role.startswith("funded")]
        if chain:
            t = make_table(["Funded by", "Label", "Whom", "How much", "When", "Its transactions"])
            for i, n in enumerate(chain[:40]):
                t.insertRow(i)
                for col, it in enumerate([item(n.address, mono=True), item(n.tag or "—"), item(short(n.parent), mono=True),
                                          item(n.amount, True), item(n.when.astimezone().strftime("%d.%m.%Y") if n.when else ""),
                                          item(n.txs, True)]):
                    t.setItem(i, col, it)
            t.resizeColumnsToContents()
            t.setFixedHeight(min(360, 44 + 34 * min(40, len(chain))))
            t.cellDoubleClicked.connect(lambda r, _c: self.show_wallet(t.item(r, 0).text(), tr.chain_id))
            L.addWidget(fold(f"Where the money came from — {len(chain)} steps (details)", t, False))
        L.addWidget(label("Everything above comes from the blockchain and official explorer labels. A person's name isn't "
                          "stored on-chain: only the exchange can reveal it, on an official request.", "faint",
                          wrap=True))
        return c

    # ---------- что держит
    def _holdings_card(self, priced, other, total, checked=0) -> QFrame:
        c, L = card("card")
        top = QHBoxLayout()
        top.addWidget(label("Current holdings", "section"))
        top.addStretch(1)
        top.addWidget(label(f"≈ ${finder.fmt(total)}", "tileValue"))
        L.addLayout(top)
        stocks = sum(h.value for h in priced if h.kind.startswith("Stock") and h.value)
        if stocks:
            L.addWidget(label(f"Of which tokenized stocks: ≈ ${finder.fmt(stocks)}", "hint"))
        t = make_table(["Asset", "Type", "Amount", "Price $", "Value $", "Price source", "Name"])
        for i, h in enumerate(priced):
            t.insertRow(i)
            src = "Binance" if not h.contract else ("✓ " + h.src if "=" in h.src else h.src)
            for col, it in enumerate([item(h.symbol), item(h.kind), item(finder.fmt(h.amount), True),
                                      item(finder.fmt(h.price) if h.price else "", True),
                                      item(finder.fmt(h.value) if h.value else "", True), item(src), item(h.name)]):
                t.setItem(i, col, it)
        t.resizeColumnsToContents()
        t.setFixedHeight(min(380, 44 + 34 * max(1, len(priced))))
        L.addWidget(t)
        if other:
            thin = [h.symbol for h in other if "unreliable" in h.kind or "disagree" in h.kind]
            fake = [h.symbol for h in other if h.kind.startswith("Fake") or _spam(h.symbol, h.name)]
            nopx = [h.symbol for h in other if h.symbol not in thin and h.symbol not in fake]
            parts = []
            if thin:
                parts.append(f"unreliable price (low liquidity or venues disagree) — {len(thin)}: "
                             + ", ".join(thin[:8]))
            if nopx:
                parts.append(f"no DEX price (often unsolicited spam) — {len(nopx)}: "
                             + ", ".join(nopx[:8]))
            if fake:
                parts.append(f"fakes of well-known coins — {len(fake)}")
            L.addWidget(label(f"Left out of the total: {len(other)} tokens: " + "; ".join(parts) + ".", "faint", wrap=True))
        L.addWidget(label(f"Tokens checked: {checked}. Balances are current. A price counts only if "
                          f"the token has ≥ ${owner.MIN_RESERVE_USD:,} of pool liquidity. Prices are cross-checked on two venues "
                          "(GeckoTerminal and DexScreener): more than 5% apart — left out of the total. ETH — Binance.".replace(",", " "),
                          "faint", wrap=True))
        return c

    # ---------- вопросы к Nova AI
    def ask_ai(self, q: str):
        models = links.nova_models()
        if not models:
            self.say("I understand screenshots, transaction hashes (0x…, 66 characters) and wallet addresses (0x…, 42 characters). "
                     "Free-form questions need Nova AI — start it (Ollama) first.")
            return
        model = links.pick_model(models, wanted=self.db.get_setting("nova_model"))
        msg = self.say("")
        ctx = self.context_text or "No data yet — nothing has been searched."

        def done(ans):
            msg.set_text(_html(ans))

        self._run(msg, lambda progress: (progress(0, 0, f"Nova AI ({model}) is thinking…"),
                                         links.nova_analyze(model, q, ctx))[1], done, "Nova AI")

    def _summary_text(self, f: finder.Found) -> str:
        m = f.matches[0]
        im = f.impact or {}
        lines = [f"Buyer found: {m.t.receiver} on {f.chain.name}.",
                 f"Bought {finder.fmt(m.t.amount)} {m.t.token} at {m.t.time:%Y-%m-%d %H:%M:%S} UTC, from: {m.t.sender}.",
                 f"Match: {m.label}. Candidates in total: {len(f.matches)}."]
        if im.get("kind") == "asset":
            lines.append(f"Price of {im['symbol']} before the buy ${finder.fmt(im.get('price_before'))}, buy price "
                         f"${finder.fmt(im.get('implied_price'))}, after 15 min {im.get('ch15')}, after 1 h {im.get('ch60')}%, "
                         f"amount ≈ ${finder.fmt(im.get('usd'))}.")
        return "\n".join(lines)


def _delta(sec: float) -> str:
    s = abs(int(round(sec)))
    if s < 1:
        return "to the second"
    m, s2 = divmod(s, 60)
    return (f"{m} min {s2} s" if m else f"{s2} s") + (" later" if sec > 0 else " earlier")


def _html(text: str) -> str:
    import html
    return html.escape(text).replace("\n", "<br>")
