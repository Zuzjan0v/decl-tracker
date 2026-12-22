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
    L.addWidget(label("КОРОТКО", "summaryHead"))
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
        self.attach.setToolTip("Прикрепить скриншот")
        self.attach.setCursor(Qt.CursorShape.PointingHandCursor)
        self.attach.clicked.connect(self._pick)
        self.edit = _Edit(self)
        self.edit.setPlaceholderText("Перетащите один или много скриншотов, вставьте (Ctrl+V) хеш, адрес или задайте вопрос…")
        self.go = QPushButton()
        self.go.setIcon(icons.icon("send", theme.ON_ACCENT, size=18))
        self.go.setIconSize(QSize(18, 18))
        self.go.setAccessibleName("Отправить")
        self.go.setObjectName("sendBtn")
        self.go.setCursor(Qt.CursorShape.PointingHandCursor)
        self.go.setToolTip("Отправить (Enter)")
        self.go.clicked.connect(self._send)
        lay.addWidget(self.attach, 0, Qt.AlignmentFlag.AlignBottom)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.go, 0, Qt.AlignmentFlag.AlignBottom)

    def _pick(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Скриншоты транзакций (можно выбрать несколько)", "",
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
        mbar.addWidget(label("КАРТА ДЕНЕГ", "eyebrow"))
        mbar.addStretch(1)
        mbar.addWidget(label("щелчок по кошельку — раскрыть · колесо — масштаб", "faint"))
        mbar.addWidget(button("", "ghost", lambda: self.map.relax(60), icon="refresh", tip="Разложить карту заново"))
        ml.addLayout(mbar)
        ml.addWidget(self.map, 1)
        legend = QHBoxLayout()
        legend.setContentsMargins(16, 4, 16, 8)
        legend.setSpacing(14)
        for col, t in ((theme.GOOD, "купил"), (theme.BAD, "продал"), (theme.MUTED, "пополнил"),
                       (theme.INFO, "связан"), (theme.FAINT, "держит")):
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
        foot = label("Ищет по публичным данным блокчейна. Сделки внутри бирж (Binance, Bybit) в блокчейн не попадают.",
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
        t = label("Что разбираем?", "hero")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        s = label("Скриншот, хеш, адрес или вопрос — «кто продал биткоин за последние 15 минут». Слева появится "
                  "карта денег, здесь — проверенные подробности.",
                  "sub", wrap=True)
        s.setAlignment(Qt.AlignmentFlag.AlignCenter)
        s.setMaximumWidth(720)
        eb = label("РАССЛЕДОВАНИЕ", "eyebrow")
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
            ("image", "Скриншоты транзакций", "перетащите один или сразу много", self.composer_pick),
            ("hash", "Хеш транзакции", "вставьте 0x… в поле ниже", lambda: self.composer.edit.setFocus()),
            ("up", "Крупные сделки", "монета + время → кто купил или продал", self._whale_hint),
            ("wallet", "Адрес кошелька", "покажу, что он покупал", lambda: self.composer.edit.setFocus()),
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
        self.say("Напишите монету или акцию и время — например <b>PEPE 09.12.2026 21:15</b>, "
                 "<b>тесла вчера 18:00</b>, <b>ETH сегодня 14:30 UTC ±5 мин</b> или <b>кто продал биткоин за "
                 "последние 15 минут</b>. Со словом «продал» ищу продавцов, иначе — покупателей. Время — по вашим "
                 "часам, если не указано UTC или МСК.")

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
            self.say("Для поиска в блокчейне нужен ключ Etherscan. Откройте <b>Настройки</b> слева и вставьте его.")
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
            msg.set_text(f"<span style='color:{theme.BAD}'>Не получилось.</span> {err.splitlines()[0] if err else ''}")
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
            self.say("Это не картинка. Пришлите скриншоты в формате PNG, JPG, BMP или WEBP.")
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
            self.say(f"Принял ещё {len(paths)} скриншот(ов) — начну, как только закончу текущий поиск.")

    def on_image_single(self, path: str):
        self._post(UserMsg("", path))
        self._title("Скриншот " + datetime.now().strftime("%H:%M"))
        msg = self.say("Смотрю скриншот…")
        force = self.db.get_setting("always_nova", "0") == "1"
        self._run(msg, lambda progress: finder.clues_from_image(path, progress, force),
                  lambda c: self._got_clues(msg, c), "Распознавание")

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
            self._title(f"Пачка скриншотов · {datetime.now():%H:%M}")
            self.batch["msg"] = self.say(self._batch_head())
        if not self.queue:
            return self._batch_finish()
        self._batch_item(self.queue.pop(0))

    def _batch_head(self) -> str:
        b = self.batch
        return (f"Получил <b>{b['total']}</b> скриншот(ов). Обрабатываю по очереди — по каждому покажу аккаунт, "
                f"сумму, время и 15-минутный график, а в конце соберу общую таблицу. Готово: {b['done']} из {b['total']}.")

    def _batch_item(self, path: str):
        b = self.batch
        n = b["done"] + 1
        name = os.path.basename(path)
        self._post(UserMsg(f"{n} из {b['total']} · {name}", path))
        msg = self.say(f"Скриншот {n} из {b['total']}: распознаю и ищу покупателя…")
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
                row["status"] = "Облигации — крипто-аккаунта нет"
                msg.set_text("Это таблица сделок с облигациями — в блокчейне её нет, аккаунта у такой покупки нет. "
                             "Её можно загрузить в раздел «Декларации».")
            elif f is None:
                miss = c.missing()
                row["status"] = "Не хватает: " + ", ".join(miss)
                msg.set_text((f"Со скриншота понял: <b>{c.describe()}</b>. " if c.describe() else "") +
                             f"Не хватает: <b>{', '.join(miss)}</b> — этот скриншот пропускаю. "
                             "Допишите данные сообщением после пачки, и я найду аккаунт.")
            else:
                self.show_found(msg, f)
                if f.matches:
                    m = f.matches[0]
                    twins = [x for x in f.matches if x.label == "Точное"] if not f.by_hash else []
                    row.update(status=(f"Несколько точных ({len(twins)})" if len(twins) > 1 else
                                       "По хешу" if f.by_hash else f"{m.label} совпадение"),
                               addr=m.t.receiver, amount=m.t.amount, token=m.t.token,
                               time=m.t.time.astimezone().strftime("%d.%m.%Y %H:%M:%S"), chain=f.chain.name, chain_id=f.chain.id)
                    im = f.impact or {}
                    row.update(usd=im.get("usd"), ch15=im.get("ch15"), bar=im.get("bar_change"))
                else:
                    row["status"] = "Не найден"
            b["rows"].append(row)
            b["done"] += 1
            b["msg"].set_text(self._batch_head())

        def failed(err):
            b["rows"].append({"n": n, "file": name, "status": "Ошибка: " + (err.splitlines()[0] if err else ""),
                              "addr": "", "amount": "", "token": "", "usd": None, "time": "", "chain": "",
                              "ch15": None, "bar": None, "chain_id": None})
            b["done"] += 1
            b["msg"].set_text(self._batch_head())

        self._run(msg, job, done, f"Скриншот {n} из {b['total']}", failed)

    def _batch_finish(self):
        b, self.batch = self.batch, None
        rows = b["rows"]
        found = [r for r in rows if r["addr"]]
        msg = self.say(f"Готово: обработано <b>{len(rows)}</b> скриншот(ов), аккаунт найден у <b>{len(found)}</b>. "
                       "Общая таблица ниже. Двойной щелчок по строке — что ещё покупал этот аккаунт.")
        t = make_table(["№", "Файл", "Итог", "Аккаунт покупателя", "Сумма", "Токен", "≈ $", "Время (ваше)", "Сеть",
                        "Через 15 мин", "15-мин свеча"])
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
        self._title(f"Пачка: найдено {len(found)} из {len(rows)}")
        acts = QHBoxLayout()
        acts.addWidget(button("Сохранить таблицу в Excel", "primary", lambda: self.win.export(t, "покупатели")))
        if found:
            acts.addWidget(button("Копировать все адреса", "", lambda: (
                copy("\n".join(dict.fromkeys(r["addr"] for r in found))), self.win.status("Адреса скопированы"))))
        acts.addStretch(1)
        w = QWidget()
        w.setLayout(acts)
        msg.add(w)
        self.context_text = "Итоги пачки скриншотов:\n" + "\n".join(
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
            msg.set_text("Это <b>таблица сделок с облигациями</b> из декларации, а не крипто-покупка.<br><br>"
                         "Облигации покупают через брокера — в блокчейн они не попадают, поэтому крипто-аккаунта у "
                         "такой покупки <b>нет</b>, и найти его невозможно. Покупатель указан в самой декларации — "
                         "загрузите скриншот в раздел <b>«Декларации»</b> слева, и я соберу все сделки в таблицу.")
            return
        miss = c.missing()
        if miss == ["сумма"]:
            q = finder.whale_query(c.ocr_text or "")
            q.ticker = q.ticker or c.symbol
            q.contract = q.contract or c.contract
            if q.when_local and (q.ticker or q.contract):
                self.pending = None
                msg.set_text("Суммы на скриншоте нет — покажу самых крупных покупателей этой монеты в это время.")
                return self.show_whales(q)
        if miss:
            self.pending = c
            seen = c.describe()
            msg.set_text((f"Со скриншота понял: <b>{seen}</b>.<br>" if seen else "") +
                         f"Не хватает: <b>{', '.join(miss)}</b>. Напишите это сообщением, например: "
                         f"<i>350 USDT 08.12.2026 21:03:47</i> — и я продолжу поиск.")
            return
        self.pending = None
        key = self._key()
        if not key:
            return
        msg.set_text(f"Вижу: <b>{c.describe()}</b>. Ищу аккаунт покупателя в блокчейне…"
                     + (" <span style='color:%s'>(часть данных прочитала Nova AI)</span>" % theme.MUTED if c.used_nova else ""))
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

        self._run(msg, job, lambda f: self.show_found(msg, f), "Поиск покупателя")

    # ---------- результат
    def show_found(self, msg: BotMsg, f: finder.Found):
        self.last_found = f
        if f.tz is not None:
            self.db.set_setting("tz_guess", str(f.tz))
        if not f.matches:
            msg.set_text("Подходящих покупок не нашлось. Проверьте сумму и время на скриншоте.")
            return
        m = f.matches[0]
        twins = [x for x in f.matches if x.label == "Точное"] if not f.by_hash else []
        if len(twins) > 1:
            msg.set_text(f"Нашёл <b>{len(twins)} аккаунта</b> с точно такой же суммой в ту же минуту — ниже ближайший "
                         "по времени. Чтобы выбрать точно, пришлите время с секундами или хеш транзакции.")
        elif f.by_hash:
            msg.set_text("Нашёл транзакцию. Вот покупатель:")
        else:
            msg.set_text(f"Нашёл аккаунт покупателя — <b>{m.label.lower()} совпадение</b> по сумме и времени.")
        loc_t = m.t.time.astimezone()
        usd0 = (f.impact or {}).get("usd")
        lines = [f"Аккаунт <b>{m.t.receiver}</b>",
                 f"купил <b>{finder.fmt(m.t.amount)} {m.t.token}</b>" + (f" (≈ ${finder.fmt(usd0)})" if usd0 else "") +
                 f" — <b>{loc_t:%d.%m.%Y %H:%M:%S}</b> по вашему времени ({ago(m.t.time)}), сеть {f.chain.name}.",
                 f"Совпадение: <b>{m.label.lower()}</b>" + ("" if f.by_hash else f" (сумма ±{m.amount_diff_pct:.3f}%, время {_delta(m.time_diff_s)})") + "."]
        if getattr(f, "buyer_contract", False):
            lines.append("Это <b>контракт</b> (бот или смарт-кошелёк) — ниже автоматически проверю, кто за ним стоит.")
        msg.add(summary_card(lines))
        msg.add(self._result_card(f))
        if f.impact:
            msg.add(self._impact_card(f))
        acts = QHBoxLayout()
        acts.setSpacing(8)
        acts.addWidget(button("Что ещё покупал этот аккаунт →", "primary",
                              lambda: self.show_wallet(m.t.receiver, f.chain.id)))
        acts.addWidget(button("blockscan", "", lambda: open_url(crypto.blockscan_tx_url(m.t.hash)),
                              "Открыть сделку на blockscan.com"))
        if f.impact and f.impact.get("symbol"):
            acts.addWidget(button("TradingView", "", lambda: open_url(
                crypto.tradingview_url(f"{f.impact['symbol']}USDT").replace("interval=1", "interval=15"))))
        acts.addWidget(button("🔔 Следить", "", lambda: self.win.watch(m.t.receiver, f.chain.id)))
        if len(f.matches) > 1:
            acts.addWidget(button(f"Другие варианты ({len(f.matches) - 1})", "", lambda: self._others(f)))
        acts.addStretch(1)
        w = QWidget()
        w.setLayout(acts)
        msg.add(w)
        self.context_text = self._summary_text(f)
        self._map_found(f, m)
        if getattr(f, "buyer_contract", False) and self.batch is None:
            self.followups.append(lambda: self.show_wallet(
                m.t.receiver, f.chain.id, "Покупатель — контракт (бот или смарт-кошелёк), ищу владельца."))
        self._title(f"{finder.fmt(m.t.amount)} {m.t.token} · {short(m.t.receiver)}")

    def _result_card(self, f: finder.Found) -> QFrame:
        m = f.matches[0]
        c, L = card("result")
        top = QHBoxLayout()
        top.addWidget(label("Аккаунт покупателя", "statLabel"))
        top.addStretch(1)
        badge = label(f"{m.label} совпадение", "badgeGood" if m.label in ("Точное", "Высокое") else "badgeWarn")
        top.addWidget(badge)
        L.addLayout(top)
        row = QHBoxLayout()
        addr = label(m.t.receiver, "bigAddr")
        addr.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(addr)
        cp = button("Копировать", "", lambda: (copy(m.t.receiver), self.win.status("Адрес скопирован")))
        row.addWidget(cp)
        row.addStretch(1)
        L.addLayout(row)
        local = m.t.time.astimezone()
        usd = f.impact.get("usd") if f.impact else None
        facts = [
            ("Сумма покупки", f"{finder.fmt(m.t.amount)} {m.t.token}"),
            ("В долларах", f"≈ ${finder.fmt(usd)}" if usd else "—"),
            ("Время покупки (ваше)", local.strftime("%d.%m.%Y  %H:%M:%S") + f"  ({ago(m.t.time)})"),
            ("Оно же по UTC", m.t.time.strftime("%d.%m.%Y  %H:%M:%S")),
            ("Сеть", f.chain.name),
            ("Откуда пришли токены", short(m.t.sender)),
        ]
        if f.initiator and f.initiator.lower() != m.t.receiver.lower():
            facts.append(("Подписал транзакцию", short(f.initiator)))
        if not f.by_hash:
            facts.append(("Точность", f"сумма ±{m.amount_diff_pct:.3f}%, время {_delta(m.time_diff_s)}"))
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
            L.addWidget(label("Влияние на цену", "section"))
            L.addWidget(label(im.get("text", ""), "hint", wrap=True))
            return c
        m = f.matches[0]
        head = QHBoxLayout()
        head.addWidget(label(f"Как покупка отразилась на цене {im['symbol']} · 15-минутный график", "section"))
        head.addStretch(1)
        head.addWidget(label(im["source"], "faint"))
        L.addLayout(head)
        tiles = QGridLayout()
        tiles.setSpacing(10)

        def pct(v):
            if v is None:
                return "ждём…", theme.FAINT
            return f"{v:+.2f}%", theme.GOOD if v > 0 else theme.BAD if v < 0 else theme.MUTED

        items = [("Цена до покупки", f"${finder.fmt(im['price_before'])}" if im.get("price_before") else "—", None)]
        if im.get("implied_price"):
            items.append(("Цена покупки", f"${finder.fmt(im['implied_price'])}", None))
        else:
            items.append(("Сумма покупки (по рынку)", f"≈ ${finder.fmt(im['usd'])}" if im.get("usd") else "—", None))
        for name, key in (("Через 15 минут", "ch15"), ("Через 1 час", "ch60"),
                          ("Макс. рост за 15 мин", "max_up15"), ("Макс. падение за 15 мин", "max_down15")):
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
                                   f"{im['symbol']} · свечи 15 минут · время UTC"))
        bar = im.get("bar")
        if bar is not None and im.get("bar_change") is not None:
            L.addWidget(label(f"15-минутная свеча с покупкой ({bar.time:%H:%M}–{(bar.time + timedelta(minutes=15)):%H:%M} UTC): "
                              f"{im['bar_change']:+.2f}% от открытия до закрытия. Голубая линия — момент покупки, "
                              "жёлтая — цена, по которой купили.", "faint", wrap=True))
        L.addWidget(label("Важно: одна покупка редко двигает цену крупного токена — график показывает рынок в этот "
                          "момент, а не доказывает влияние именно этой сделки.", "faint", wrap=True))
        return c

    # ---------- крупные покупки: монета/акция + время → кошельки
    def show_whales(self, q: finder.WhaleQuery):
        key = self._key()
        if not key:
            return
        tzl = f"UTC{q.tz:+d}" if q.tz else "UTC"
        what = "продажи" if q.side == "sell" else "покупки"
        when = (f"за <b>{q.relative}</b> (до {datetime.now():%H:%M} по вашему времени)" if q.relative else
                f"около <b>{q.when_local:%d.%m.%Y %H:%M}</b> ({tzl}, окно ±{q.window_min} мин)")
        msg = self.say(f"Ищу самые крупные {what} <b>{q.ticker or short(q.contract)}</b> {when}…")
        self._title(f"{'📉' if q.side == 'sell' else '🐋'} {q.ticker or short(q.contract)} · {q.when_local:%d.%m %H:%M}")
        if (q.ticker or "").upper() in ("БИТКОИН", "BITCOIN", "BTC", "БИТОК"):
            self.followups.append(lambda: self.show_btc(q))         # затем — сама сеть Bitcoin
        self._run(msg, lambda progress: finder.find_whales(key, q, progress),
                  lambda r: self._whales_done(msg, r), f"Крупные {what}")

    def show_btc(self, q: finder.WhaleQuery):
        when = q.when_local - timedelta(hours=q.tz)
        when = when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when.astimezone(timezone.utc)
        msg = self.say("Теперь сама сеть <b>Bitcoin</b> (mempool.space): ищу крупнейшие переводы BTC за это время…")
        self._run(msg, lambda progress: btc.btc_whales(when, q.window_min, progress),
                  lambda r: self._btc_done(msg, r, q), "Bitcoin")

    def _btc_done(self, msg: BotMsg, r, q: finder.WhaleQuery):
        if not r.blocks:
            msg.set_text("В сети Bitcoin за это время новых блоков не было (блок выходит в среднем раз в 10 минут) — "
                         "переводов, попавших в блокчейн, ещё нет. Попробуйте окно пошире.")
            return
        bl = ", ".join(f"{h} ({t.astimezone():%H:%M})" for h, t, _ in r.blocks)
        msg.set_text(f"Сеть <b>Bitcoin</b>: блоки {bl}. Проверил {r.checked} крупнейших транзакций."
                     + (f" Ещё {r.skipped_blocks} блоков не смотрел — сузьте окно." if r.skipped_blocks else "")
                     + f"<br><span style='color:{theme.MUTED}'>Здесь видны <b>переводы</b>, а не продажи: кто именно "
                       "продал на бирже, блокчейн не показывает. Адреса бирж mempool.space не подписывает — «Тип» "
                       "определён по форме транзакции. Перекладку сдачи на свои адреса не считаю.</span>")
        if not r.moves:
            return
        self._map_btc(r)
        m0 = r.moves[0]
        lines = [f"Самый крупный перевод: <b>{finder.fmt(m0.moved)} BTC</b>"
                 + (f" (≈ ${finder.fmt(m0.usd)})" if m0.usd else "")
                 + f" — <b>{m0.time.astimezone():%d.%m.%Y %H:%M}</b> по вашему времени (время блока).",
                 f"Тип: {m0.kind.lower()}. Получатель: <b>{m0.receivers[0][0] if m0.receivers else '—'}</b>.",
                 f"Переводов больше 10 BTC: {sum(1 for m in r.moves if m.moved >= 10)} из {len(r.moves)} показанных."]
        msg.add(summary_card(lines))
        t = make_table(["№", "BTC", "$", "Тип", "Время (ваше)", "Блок", "Главный получатель", "Отправитель",
                        "Входов/выходов", "Транзакция"])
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
        msg.add(fold(f"Крупнейшие переводы BTC ({len(r.moves)}) — двойной щелчок открывает транзакцию на mempool.space",
                     t, True))
        self.context_text += ("\n\nСеть Bitcoin, крупнейшие переводы:\n" + "\n".join(
            f"{m.txid} {finder.fmt(m.moved)} BTC {m.kind} {m.time:%H:%M} UTC" for m in r.moves))

    def _whales_done(self, msg: BotMsg, r: finder.WhaleResult):
        tok, tz = r.token, r.tz
        loc = lambda d: d + timedelta(hours=tz)  # noqa: E731 — время в поясе запроса
        tzl = f"UTC{tz:+d}" if tz else "UTC"
        ch = crypto.chain_by_id(tok.chain_id)
        a, b = r.when_utc - timedelta(minutes=r.window_min), r.when_utc + timedelta(minutes=r.window_min)
        S_ = r.side == "sell"
        W = (lambda buy, sell: sell if S_ else buy)  # noqa: E731 — слова для покупателей / продавцов
        head = (f"Крупнейшие {W('покупатели', 'продавцы')} <b>{tok.symbol}</b> ({tok.name or tok.symbol}, сеть {ch.name}) "
                f"с {loc(a):%H:%M} до {loc(b):%H:%M} {tzl}. Просмотрел <b>{r.total_transfers}</b> переводов, "
                f"проверил {r.checked} крупнейших сделок.")
        if tok.symbol.upper() in ("WBTC", "CBBTC", "TBTC"):
            head += ("<br><span style='color:%s'>Сам блокчейн Bitcoin программа не читает: здесь — биткоин в Ethereum "
                     "(токен %s, 1 токен = 1 BTC). Продажи и покупки на биржах (Binance, Bybit…) в блокчейн не попадают."
                     "</span>" % (theme.MUTED, tok.symbol))
        if tok.is_stock:
            head += ("<br><span style='color:%s'>Это токенизированная акция: 1 токен ≈ 1 акция. Покупки на обычной "
                     "бирже (через брокера) не публичны — видны только покупки токена в блокчейне.</span>" % theme.MUTED)
        if r.truncated:
            head += "<br><span style='color:%s'>Переводов очень много — просмотрена часть; сузьте окно (±5 мин).</span>" % theme.WARN
        if not r.whales:
            msg.set_text(head + f"<br><br>{W('Покупок', 'Продаж')} в это время не нашлось. Попробуйте "
                         "другое время или окно пошире (например, ±30 мин).")
            return
        msg.set_text(head)
        self._map_whales(r)
        w0 = r.whales[0]
        real = [w for w in r.whales if w.kind.startswith(W("Покупка", "Продажа"))]
        botn = sum(1 for w in real if "смарт" in w.kind)
        botn += sum(1 for w in r.whales if "Бот" in w.kind)
        lines = [f"Самая крупная {W('покупка', 'продажа')}: <b>{w0.wallet}</b>",
                 f"{W('купил', 'продал')} <b>{finder.fmt(w0.amount)} {tok.symbol}</b> " +
                 (f"{W('за', 'и получил')} <b>{w0.paid}</b>" if w0.paid else (f"(≈ ${finder.fmt(w0.usd)} по цене DEX)" if w0.usd else "")) +
                 f" — <b>{w0.first.astimezone():%d.%m.%Y %H:%M:%S}</b> по вашему времени.",
                 f"{'Это бот/контракт.' if ('Бот' in w0.kind or 'смарт' in w0.kind) else 'Тип: ' + w0.kind.lower() + '.'}"
                 + (f" {W('Продал', 'Купил')} за это же окно: {finder.fmt(w0.sold)} {tok.symbol}." if w0.sold else ""),
                 f"Всего {W('покупателей', 'продавцов')} в окне: {len(real)}" + (f", из них похожи на ботов/контракты: {botn}" if botn else "") + "."]
        msg.add(summary_card(lines))
        c, L = card("result")
        top = QHBoxLayout()
        top.addWidget(label(W("Самый крупный покупатель", "Самый крупный продавец"), "statLabel"))
        top.addStretch(1)
        top.addWidget(label(w0.kind, "badgeGood" if w0.kind.startswith(W("Покупка", "Продажа")) else "badgeWarn"))
        L.addLayout(top)
        row = QHBoxLayout()
        addr = label(w0.wallet, "bigAddr")
        addr.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(addr)
        row.addWidget(button("Копировать", "", lambda: (copy(w0.wallet), self.win.status("Адрес скопирован"))))
        row.addStretch(1)
        L.addLayout(row)
        facts = [(W("Крупнейшая покупка", "Крупнейшая продажа"), f"{finder.fmt(w0.amount)} {tok.symbol}"),
                 ("В долларах", (f"${finder.fmt(w0.usd)} — точно, {W('заплатил', 'получил')} {w0.paid}" if w0.paid else
                                 f"≈ ${finder.fmt(w0.usd)} (по цене на DEX)") if w0.usd else "—"),
                 (W("Время покупки (ваше)", "Время продажи (ваше)"), w0.first.astimezone().strftime("%d.%m.%Y  %H:%M:%S") + f"  ({ago(w0.first)})"),
                 ("Оно же по UTC", w0.first.strftime("%d.%m.%Y  %H:%M:%S")),
                 (W("Всего купил за окно", "Всего продал за окно"),
                  f"{finder.fmt(w0.total)} {tok.symbol} ({w0.count} {W('покуп.', 'прод.')})"),
                 (W("Продал за то же окно", "Купил за то же окно"), f"{finder.fmt(w0.sold)} {tok.symbol}" + (" — похоже на бота/маркет-мейкера"
                                                                                 if w0.sold > w0.total * 0.5 else "")
                  if w0.sold else "ничего"),
                 ("Сеть", ch.name), ("Хеш сделки", short(w0.tx))]
        if w0.signer and w0.signer != w0.wallet:
            facts.append(("Транзакцию подписал", short(w0.signer)))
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
        acts0 = QHBoxLayout()
        acts0.addWidget(button("Что ещё покупал этот кошелёк →", "primary", lambda: self.show_wallet(w0.wallet, tok.chain_id)))
        acts0.addWidget(button("Сделка на blockscan", "", lambda: open_url(crypto.blockscan_tx_url(w0.tx))))
        acts0.addWidget(button("🔔 Следить", "", lambda: self.win.watch(w0.wallet, tok.chain_id)))
        acts0.addStretch(1)
        L.addLayout(acts0)
        msg.add(c)
        if r.candles15:
            cc, CL = card("card")
            CL.addWidget(label(f"{tok.symbol} · 15-минутный график ({r.source}). Голубая линия — указанное время.", "section"))
            CL.addWidget(chart_view(r.candles15, r.when_utc, None, f"{tok.symbol} · свечи 15 минут · время UTC"))
            msg.add(cc)
        t = make_table(["№", "Кошелёк", "Тип", W("Крупнейшая покупка", "Крупнейшая продажа"), "$",
                        W("Оплата", "Получил"), "Время (ваше)", "Как давно", W("Всего купил", "Всего продал"),
                        W("Покупок", "Продаж"), W("Продал за окно", "Купил за окно")])
        for i, w in enumerate(r.whales):
            t.insertRow(i)
            for col, it in enumerate([item(i + 1, True), item(w.wallet, data=w.wallet, mono=True), item(w.kind),
                                      item(finder.fmt(w.amount), True), item(finder.fmt(w.usd) if w.usd else "", True),
                                      item(w.paid or ("≈ по цене DEX" if w.usd else "")),
                                      item(w.first.astimezone().strftime("%d.%m %H:%M:%S")), item(ago(w.first)),
                                      item(finder.fmt(w.total), True), item(w.count, True),
                                      item(finder.fmt(w.sold) if w.sold else "—", True)]):
                if col == 2 and w.kind.startswith(("Покупка", "Продажа")):
                    it.setForeground(QColor(theme.GOOD if w.kind.startswith("Покупка") else theme.BAD))
                t.setItem(i, col, it)
        t.resizeColumnsToContents()
        t.setFixedHeight(min(460, 44 + 34 * len(r.whales)))
        t.cellDoubleClicked.connect(lambda rr, _c: self.show_wallet(t.item(rr, 1).text(), tok.chain_id))
        msg.add(fold(f"Все {W('покупатели', 'продавцы')} ({len(r.whales)}) — двойной щелчок по строке открывает аккаунт",
                     t, True))
        msg.add(label(W("Что значит «Тип»: DEX — покупка прямо в блокчейне (без биржи). Агрегатор — через сервис, "
                        "который ищет лучшую цену (1inch и похожие). Смарт-кошелёк / бот — покупает программа, а не "
                        "человек вручную. Выпуск — куплено у самого эмитента токена.",
                        "Что значит «Тип»: DEX — продажа прямо в блокчейне (без биржи). Агрегатор — через сервис, "
                        "который ищет лучшую цену. Погашение — токен вернули эмитенту. Перевод — токены ушли на другой "
                        "адрес (часто на биржу перед продажей), сама продажа тогда не видна."), "faint", wrap=True))
        acts = QHBoxLayout()
        acts.addWidget(button("Сохранить в Excel", "", lambda: self.win.export(t, f"{W('покупатели', 'продавцы')}_{tok.symbol}")))
        acts.addWidget(button("Копировать все адреса", "", lambda: (
            copy("\n".join(w.wallet for w in r.whales)), self.win.status("Адреса скопированы"))))
        acts.addWidget(button("🧠 Кто из них умный", "", lambda: self.win.edge.score_many(
            [w.wallet for w in r.whales], tok.chain_id), tip="Проверить по прошлым сделкам, покупают ли они до роста"))
        acts.addWidget(button("🔗 Связи между ними", "", lambda: self.win.edge.run_links(
            [w.wallet for w in r.whales], tok.chain_id), tip="Не один ли владелец за разными кошельками"))
        sym = tok.binance or tok.symbol.upper()
        if not tok.is_stock:
            acts.addWidget(button("TradingView", "", lambda: open_url(
                crypto.tradingview_url(f"{sym}USDT").replace("interval=1", "interval=15"))))
        acts.addStretch(1)
        w2 = QWidget()
        w2.setLayout(acts)
        msg.add(w2)
        bots = [w for w in r.whales[:3] if ("смарт" in w.kind or "Бот" in w.kind)]
        for w in bots:
            self.followups.append(lambda w=w: self.show_wallet(
                w.wallet, tok.chain_id, f"{W('Покупатель', 'Продавец')} <b>{short(w.wallet)}</b> похож на бота/контракт — ищу владельца."))
        self.context_text = (f"Крупнейшие {W('покупатели', 'продавцы')} {tok.symbol} ({tok.name}) {loc(a):%d.%m.%Y %H:%M}–{loc(b):%H:%M} {tzl}:\n"
                             + "\n".join(f"{i + 1}. {w.wallet} {w.kind} {finder.fmt(w.amount)} {tok.symbol} "
                                         f"≈${finder.fmt(w.usd) if w.usd else '?'} в {w.first:%H:%M:%S} UTC, всего {finder.fmt(w.total)}, {W('продал', 'купил')} {finder.fmt(w.sold)}"
                                         for i, w in enumerate(r.whales)))

    def _others(self, f: finder.Found):
        msg = self.say(f"Все подходящие варианты ({len(f.matches)}):")
        t = make_table(["Совпадение", "Аккаунт", "Сумма", "Время (ваше)", "Разница"])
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
        msg.add(label("Двойной щелчок по строке — покупки этого аккаунта.", "faint"))

    # ---------- кошелёк
    # ---------- карта денег
    def _map_done(self, focus: str):
        self.map.relax()
        self.map.select(focus)

    def _map_found(self, f: finder.Found, m):
        ch, buyer, src = f.chain.id, m.t.receiver.lower(), m.t.sender.lower()
        self.map.node(mapview.NodeData(buyer, short(buyer), "contract" if getattr(f, "buyer_contract", False) else "wallet",
                                       f"покупатель · {m.t.time.astimezone():%d.%m %H:%M:%S}", ch, root=True))
        self.map.node(mapview.NodeData(src, short(src), "wallet", "отправитель токенов", ch), near=buyer)
        self.map.edge(src, buyer, f"{finder.fmt(m.t.amount)} {m.t.token}", "buy")
        self._map_done(buyer)

    def _map_wallet(self, res: dict):
        a, ch = res["address"].lower(), res["chain"].id
        tr, hd = res.get("owner"), res.get("holdings")
        sub = f"держит ≈ ${finder.fmt(hd[2])}" if hd else ("контракт" if tr and tr.is_contract else "кошелёк")
        self.map.node(mapview.NodeData(a, (tr.tag if tr and tr.tag else short(a)),
                                       "contract" if tr and tr.is_contract else "wallet", sub, ch,
                                       root=not self.map.nodes))
        self.map.mark_loaded(a)
        if tr:
            exch = {addr.lower(): tag for tag, addr, _via in tr.exchanges}
            for n in tr.nodes[:16]:
                x = n.address.lower()
                kind = "exchange" if x in exch else ("contract" if n.contract else "wallet")
                parent = (n.parent or a).lower() if n.role.startswith("пополнил") else a
                if parent not in self.map.nodes:
                    self.map.node(mapview.NodeData(parent, short(parent), "wallet", "", ch), near=a)
                self.map.node(mapview.NodeData(x, exch.get(x) or n.tag or short(x), kind,
                                               n.role.split(" (")[0][:40], ch), near=parent)
                if n.role.startswith("пополнил"):
                    self.map.edge(x, parent, n.amount or "пополнил", "fund")
                else:
                    self.map.edge(x, a, n.role.split(" (")[0][:28], "link")
            for tag, addr, via in tr.exchanges[:6]:
                x, v = addr.lower(), via.lower()
                if v not in self.map.nodes:
                    self.map.node(mapview.NodeData(v, short(v), "wallet", "", ch), near=a)
                self.map.node(mapview.NodeData(x, tag, "exchange", "биржа · метка обозревателя", ch), near=v)
                self.map.edge(x, v, "пополнила", "fund")
        if hd:
            for h in sorted((h for h in hd[0] if h.value), key=lambda h: -h.value)[:4]:
                k = f"tok:{ch}:{h.contract.lower()}"
                self.map.node(mapview.NodeData(k, h.symbol, "token", f"${finder.fmt(h.value)} у кошелька", ch,
                                               extra={"contract": h.contract}), near=a)
                self.map.edge(a, k, "держит", "hold")
        self._map_done(a)

    def _map_whales(self, r: finder.WhaleResult):
        tok = r.token
        k = f"tok:{tok.chain_id}:{(tok.contract or tok.symbol).lower()}"
        sell = r.side == "sell"
        self.map.node(mapview.NodeData(k, tok.symbol, "token", ("продавцы" if sell else "покупатели") +
                                       f" · {r.when_utc.astimezone():%H:%M} ±{r.window_min} мин", tok.chain_id,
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
        self.map.node(mapview.NodeData(root, "Bitcoin", "btc", "крупнейшие переводы", None, root=not self.map.nodes))
        for m in r.moves[:5]:
            src = m.senders[0] if m.senders else ""
            dst = m.receivers[0][0] if m.receivers else ""
            if not src or not dst:
                continue
            self.map.node(mapview.NodeData(src, src[:8] + "…" + src[-4:], "btc", "отправитель", None,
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
            self.win.status(f"{d.title} — адрес биржи. Раскрывать его нет смысла: через него проходят тысячи клиентов.")
            return
        if d.kind in ("wallet", "contract") and d.id.startswith("0x"):
            n = self.map.nodes.get(d.id.lower())
            if n and n.loaded:
                self.win.status(f"{short(d.id)} уже раскрыт — подробности в колонке справа.")
                return
            if self.busy:
                self.win.status("Подождите — идёт поиск, потом раскрою этот кошелёк.")
                return
            self.show_wallet(d.id, d.chain_id)
            return
        if d.kind == "token" and d.extra.get("contract"):
            self.win.status(f"Монета {d.title}: контракт {d.extra['contract']}")

    def show_wallet(self, address: str, chain_id: int | None = None, why: str = ""):
        key = self._key()
        if not key:
            return
        if not why:
            self._title(f"👛 {short(address)}")
        msg = self.say((why + " " if why else "") + f"Проверяю аккаунт <b>{short(address)}</b>: кто за ним стоит, "
                       "что держит и последние сделки…")
        chains = finder.chains_order(chain_id or 1)

        def job(progress):
            last_err = None
            for ch in chains:
                progress(0, 0, f"Загружаю историю в сети {ch.name}…")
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
            raise crypto.ApiError(f"У этого адреса нет переводов токенов в доступных сетях. {last_err or ''}")

        self._run(msg, job, lambda r: self._wallet_done(msg, r), "Кошелёк")

    def _wallet_done(self, msg: BotMsg, res: dict):
        a, ch, trs = res["address"], res["chain"], res["transfers"]
        self._map_wallet(res)
        inc = [t for t in trs if t.receiver.lower() == a]
        first = trs[-1].time if trs else None
        msg.set_text(f"Аккаунт <b>{a}</b> в сети {ch.name}:")
        tr, hd = res.get("owner"), res.get("holdings")
        lines = []
        if tr:
            lines.append(("Это <b>контракт</b>" + (f" «{tr.contract_name}»" if tr.contract_name else "") if tr.is_contract
                          else "Это <b>обычный кошелёк</b>") + (" · ведёт себя как бот" if tr.bot_like else "") +
                         (f" · метка Etherscan: <b>{tr.tag}</b>" if tr.tag else "") + ".")
            lines.append(tr.note)
        if hd:
            stocks = sum(h.value for h in hd[0] if h.kind.startswith("Акция") and h.value)
            lines.append(f"Держит сейчас ≈ <b>${finder.fmt(hd[2])}</b>" +
                         (f", из них токенизированные акции ≈ ${finder.fmt(stocks)}" if stocks else "") + ".")
        if trs:
            last = [t for t in trs if t.hash == trs[0].hash]      # вся последняя транзакция целиком
            net: dict[str, float] = {}
            for t in last:
                d = t.amount if t.receiver.lower() == a else -t.amount if t.sender.lower() == a else 0.0
                net[t.token] = net.get(t.token, 0.0) + d
            got = ", ".join(f"{finder.fmt(v)} {k}" for k, v in net.items() if v > 0)
            gave = ", ".join(f"{finder.fmt(-v)} {k}" for k, v in net.items() if v < 0)
            what = (f"получил {got}" if got else "") + (", " if got and gave else "") + (f"отдал {gave}" if gave else "")
            lines.append(f"Последняя транзакция ({trs[0].time.astimezone():%d.%m.%Y %H:%M:%S}, {ago(trs[0].time)}): "
                         f"{what or 'переводы без изменения баланса'}.")
        if lines:
            msg.add(summary_card(lines))
        if res.get("owner"):
            msg.add(self._owner_card(res["owner"]))
        elif res.get("owner_err"):
            msg.add(label("Не удалось проследить владельца: " + res["owner_err"], "hint", wrap=True))
        if res.get("holdings"):
            msg.add(self._holdings_card(*res["holdings"]))
        elif res.get("holdings_err"):
            msg.add(label("Не удалось получить балансы: " + res["holdings_err"], "hint", wrap=True))
        tiles = QHBoxLayout()
        for name, val in (("покупок / получений", str(len(inc))), ("продаж / отправок", str(len(trs) - len(inc))),
                          ("последняя активность", ago(trs[0].time) if trs else "—"),
                          ("самая ранняя в выборке", ago(first) if first else "—")):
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
            msg.add(label("Чаще всего покупал: " + ", ".join(
                f"<b>{s['token']}</b> ×{s['count']} (всего {finder.fmt(s['amount'])}, последний раз {ago(s['last'])})"
                for s in top), "hint", wrap=True))
        t: QTableWidget = make_table(["Когда (ваше время)", "Как давно", "Действие", "Токен", "Количество", "С кем"])
        rows = trs[:60]
        t.setRowCount(len(rows))
        for r, x in enumerate(rows):
            incoming = x.receiver.lower() == a
            t.setItem(r, 0, item(x.time.astimezone().strftime("%d.%m.%Y %H:%M:%S")))
            t.setItem(r, 1, item(ago(x.time)))
            t.setItem(r, 2, item("⬇ купил / получил" if incoming else "⬆ продал / отправил"))
            t.setItem(r, 3, item(x.token))
            t.setItem(r, 4, item(f"{finder.fmt(x.amount)}", right=True))
            t.setItem(r, 5, item(short(x.sender if incoming else x.receiver), mono=True))
        for c_, wd in enumerate((170, 100, 160, 80, 140)):
            t.setColumnWidth(c_, wd)
        t.setFixedHeight(min(420, 40 + 34 * len(rows)))
        t.cellDoubleClicked.connect(lambda r, _c: open_url(crypto.blockscan_tx_url(rows[r].hash)))
        msg.add(fold(f"Последние транзакции ({len(rows)}) — двойной щелчок открывает сделку", t, True))
        acts = QHBoxLayout()
        acts.addWidget(button("Вся история и экспорт →", "primary", lambda: self.win.open_wallet(a, ch.id)))
        acts.addWidget(button("blockscan", "", lambda: open_url(crypto.blockscan_address_url(a))))
        acts.addWidget(button("🔔 Следить", "", lambda: self.win.watch(a, ch.id),
                              tip="Оповещать, когда он купит или продаст"))
        acts.addWidget(button("🧠 Умный ли он", "", lambda: self.win.edge.score_many([a], ch.id),
                              tip="Что было с ценой через сутки после его прошлых покупок"))
        acts.addWidget(button("🔗 Связанные кошельки", "", lambda: self.win.edge.run_links([a], ch.id),
                              tip="Другие кошельки, вероятно, того же владельца"))
        acts.addStretch(1)
        w2 = QWidget()
        w2.setLayout(acts)
        msg.add(w2)
        self.context_text += "\n\nИстория кошелька " + a + ":\n" + "\n".join(
            f"{x.time:%Y-%m-%d %H:%M} {'купил' if x.receiver.lower() == a else 'продал'} {finder.fmt(x.amount)} {x.token}"
            for x in rows)

    # ---------- кто стоит за аккаунтом
    def _owner_card(self, tr) -> QFrame:
        c, L = card("result")
        top = QHBoxLayout()
        top.addWidget(label("Кто стоит за аккаунтом", "section"))
        top.addStretch(1)
        kind = ("Контракт" + (f" «{tr.contract_name}»" if tr.contract_name else "")) if tr.is_contract else "Обычный кошелёк"
        if tr.bot_like:
            kind += " · похоже на бота"
        top.addWidget(label(kind, "badgeWarn" if (tr.is_contract or tr.bot_like) else "badgeGood"))
        L.addLayout(top)
        if tr.tag:
            L.addWidget(label(f"Официальная метка обозревателя: <b>{tr.tag}</b>", "botText", wrap=True))
        L.addWidget(label(f"<b>{tr.note}</b>", "botText", wrap=True))
        for tag, addr, via in tr.exchanges:
            L.addWidget(label(f"• Биржа <b>{tag}</b> ({short(addr)}) пополнила {short(via)}", "botText", wrap=True))
        keys = [n for n in tr.nodes if not n.role.startswith("пополнил")]
        if keys:
            L.addWidget(label("Ключевые адреса:", "statLabel"))
            for n in keys:
                row = QHBoxLayout()
                txt = label(f"{n.role}: <b>{n.address}</b>" + (f" — {n.tag}" if n.tag else "") +
                            (f" · {n.txs} транзакций" if n.txs else "") +
                            (f" · {n.when.astimezone():%d.%m.%Y}" if n.when else ""), "botText", wrap=True)
                txt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                row.addWidget(txt, 1)
                row.addWidget(button("Открыть", "", lambda _=False, x=n.address: self.show_wallet(x, tr.chain_id)))
                L.addLayout(row)
        for root, k in tr.common_roots[:2]:
            L.addWidget(label(f"Общий источник денег: <b>{root}</b> — ведёт к {k} ключевым адресам (одна группа).",
                              "botText", wrap=True))
        chain = [n for n in tr.nodes if n.role.startswith("пополнил")]
        if chain:
            t = make_table(["Кто пополнил", "Метка", "Кого", "Сколько", "Когда", "Транзакций у него"])
            for i, n in enumerate(chain[:40]):
                t.insertRow(i)
                for col, it in enumerate([item(n.address, mono=True), item(n.tag or "—"), item(short(n.parent), mono=True),
                                          item(n.amount, True), item(n.when.astimezone().strftime("%d.%m.%Y") if n.when else ""),
                                          item(n.txs, True)]):
                    t.setItem(i, col, it)
            t.resizeColumnsToContents()
            t.setFixedHeight(min(360, 44 + 34 * min(40, len(chain))))
            t.cellDoubleClicked.connect(lambda r, _c: self.show_wallet(t.item(r, 0).text(), tr.chain_id))
            L.addWidget(fold(f"Откуда приходили деньги — {len(chain)} шагов (подробно)", t, False))
        L.addWidget(label("Всё выше — из блокчейна и официальных меток обозревателя. Имя человека в блокчейне не "
                          "хранится: по бирже его может раскрыть только сама биржа по официальному запросу.", "faint",
                          wrap=True))
        return c

    # ---------- что держит
    def _holdings_card(self, priced, other, total, checked=0) -> QFrame:
        c, L = card("card")
        top = QHBoxLayout()
        top.addWidget(label("Что держит сейчас", "section"))
        top.addStretch(1)
        top.addWidget(label(f"≈ ${finder.fmt(total)}", "tileValue"))
        L.addLayout(top)
        stocks = sum(h.value for h in priced if h.kind.startswith("Акция") and h.value)
        if stocks:
            L.addWidget(label(f"Из них токенизированные акции: ≈ ${finder.fmt(stocks)}", "hint"))
        t = make_table(["Актив", "Тип", "Количество", "Цена $", "Стоимость $", "Цена по данным", "Название"])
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
            thin = [h.symbol for h in other if "ненадёжна" in h.kind or "расходятся" in h.kind]
            fake = [h.symbol for h in other if h.kind.startswith("Поддельный") or _spam(h.symbol, h.name)]
            nopx = [h.symbol for h in other if h.symbol not in thin and h.symbol not in fake]
            parts = []
            if thin:
                parts.append(f"цена ненадёжна (мало ликвидности или площадки расходятся) — {len(thin)}: "
                             + ", ".join(thin[:8]))
            if nopx:
                parts.append(f"нет цены на DEX (часто это спам, присланный без спроса) — {len(nopx)}: "
                             + ", ".join(nopx[:8]))
            if fake:
                parts.append(f"подделки под известные монеты — {len(fake)}")
            L.addWidget(label(f"Не вошли в итог {len(other)} токенов: " + "; ".join(parts) + ".", "faint", wrap=True))
        L.addWidget(label(f"Проверено токенов: {checked}. Балансы — на текущий момент. Цена учитывается, только если "
                          f"в пулах токена ≥ ${owner.MIN_RESERVE_USD:,} ликвидности. Цены сверяю на двух площадках "
                          "(GeckoTerminal и DexScreener): расхождение больше 5 % — в итог не беру. ETH — Binance.".replace(",", " "),
                          "faint", wrap=True))
        return c

    # ---------- вопросы к Nova AI
    def ask_ai(self, q: str):
        models = links.nova_models()
        if not models:
            self.say("Я понимаю скриншоты, хеши транзакций (0x…, 66 символов) и адреса кошельков (0x…, 42 символа). "
                     "Для ответов на свободные вопросы нужна Nova AI — запустите её с рабочего стола.")
            return
        model = links.pick_model(models, wanted=self.db.get_setting("nova_model"))
        msg = self.say("")
        ctx = self.context_text or "Данных пока нет — человек ещё ничего не искал."

        def done(ans):
            msg.set_text(_html(ans))

        self._run(msg, lambda progress: (progress(0, 0, f"Nova AI ({model}) думает…"),
                                         links.nova_analyze(model, q, ctx))[1], done, "Nova AI")

    def _summary_text(self, f: finder.Found) -> str:
        m = f.matches[0]
        im = f.impact or {}
        lines = [f"Найден покупатель {m.t.receiver} в сети {f.chain.name}.",
                 f"Купил {finder.fmt(m.t.amount)} {m.t.token} в {m.t.time:%Y-%m-%d %H:%M:%S} UTC, откуда: {m.t.sender}.",
                 f"Совпадение: {m.label}. Вариантов всего: {len(f.matches)}."]
        if im.get("kind") == "asset":
            lines.append(f"Цена {im['symbol']} до покупки ${finder.fmt(im.get('price_before'))}, цена покупки "
                         f"${finder.fmt(im.get('implied_price'))}, через 15 мин {im.get('ch15')}, через час {im.get('ch60')}%, "
                         f"сумма ≈ ${finder.fmt(im.get('usd'))}.")
        return "\n".join(lines)


def _delta(sec: float) -> str:
    s = abs(int(round(sec)))
    if s < 1:
        return "секунда в секунду"
    m, s2 = divmod(s, 60)
    return (f"{m} мин {s2} с" if m else f"{s2} с") + (" позже" if sec > 0 else " раньше")


def _html(text: str) -> str:
    import html
    return html.escape(text).replace("\n", "<br>")
