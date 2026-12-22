"""Раздел «Преимущество»: слежка с оповещениями, умные кошельки, новые токены, связанные кошельки."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QTableWidget, QTabWidget, QVBoxLayout,
    QWidget,
)

from . import crypto, edge, finder, icons, theme
from .app import (APP_NAME, Task, ago, button, copy, item, label, make_table, open_url, page_header, short,
                  with_empty)

if TYPE_CHECKING:
    from .app import MainWindow

FREE_CHAINS = [(1, "Ethereum"), (42161, "Arbitrum"), (137, "Polygon")]
POLL_SEC = 30
VERDICT_COLOR = {"Умный": theme.GOOD, "Средне": theme.MUTED, "Чаще в минус": theme.BAD, "Мало данных": theme.FAINT}


def pct(v) -> str:
    return "—" if v is None else f"{v * 100:+.1f} %"


def chain_combo() -> QComboBox:
    c = QComboBox()
    for cid, name in FREE_CHAINS:
        c.addItem(name, cid)
    return c


def fit(t: QTableWidget, rows: int, max_h: int = 420):
    t.resizeColumnsToContents()
    for c in range(t.columnCount()):
        t.setColumnWidth(c, min(t.columnWidth(c) + 12, 460))
    t.setMinimumHeight(min(max_h, 44 + 34 * max(1, rows)))


# ================================================================ слежка в фоне

class Watcher(QObject):
    """Каждые 30 с проверяет кошельки из наблюдения и сообщает о новых покупках и продажах."""
    fired = Signal(list)       # новые сигналы (edge.Signal)
    ticked = Signal(str)       # строка состояния

    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win, self.db = win, win.db
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.busy = False
        self.task = None
        self.last_ok: datetime | None = None
        self.errors: list[str] = []

    @property
    def enabled(self) -> bool:
        return self.db.get_setting("watch_on", "1") == "1"

    def set_enabled(self, on: bool):
        self.db.set_setting("watch_on", "1" if on else "0")
        self.start() if on else self.timer.stop()
        self.ticked.emit(self.state())

    def start(self):
        if self.enabled and not self.timer.isActive():
            self.timer.start(POLL_SEC * 1000)
            QTimer.singleShot(2000, self.tick)

    def targets(self) -> list:
        return [w for w in self.db.wallets() if (w["alerts"] is None or w["alerts"])]

    def state(self) -> str:
        n = len(self.targets())
        if not self.enabled:
            return "Слежка на паузе."
        if not self.db.get_setting("etherscan_key"):
            return "Нет ключа Etherscan — слежка не работает (раздел «Настройки»)."
        if not n:
            return "Слежка включена, но следить не за кем: добавьте кошелёк."
        last = f" · последняя проверка {self.last_ok.astimezone():%H:%M:%S}" if self.last_ok else ""
        err = f" · ошибка: {self.errors[-1][:80]}" if self.errors else ""
        return f"Слежу за кошельками: {n}, проверка каждые {POLL_SEC} с{last}{err}"

    def tick(self):
        key = self.db.get_setting("etherscan_key")
        wl = self.targets()
        if self.busy or not self.enabled or not key or not wl:
            self.ticked.emit(self.state())
            return
        self.busy = True
        jobs = [(w["address"], w["chain_id"], w["last_block"]) for w in wl]

        def job(progress):
            out, errs = [], []
            by_chain: dict[int, list] = {}
            for a, c, last in jobs:
                by_chain.setdefault(c, []).append((a, last))
            for c, items in by_chain.items():
                try:
                    ex = crypto.Explorer(key, c, min_interval=0.5)
                    latest = edge.latest_block(ex)
                except crypto.ApiError as e:
                    errs.append(str(e))
                    continue
                for a, last in items:
                    if last is None:                       # первая проверка: запоминаем, откуда начинать
                        out.append((a, c, latest, []))
                        continue
                    try:
                        sigs, new_last = edge.poll_wallet(ex, c, a, last + 1)
                    except crypto.ApiError as e:
                        errs.append(f"{a[:10]}…: {e}")
                        continue
                    if new_last <= last:                   # новых переводов нет — немного не доходим до вершины
                        new_last = max(last, latest - 5)
                    out.append((a, c, new_last, sigs))
            return out, errs

        def done(res):
            self.busy = False
            out, errs = res
            self.errors = errs
            fresh = []
            for a, c, last, sigs in out:
                self.db.wallet_set(a, c, last_block=last)
                for s in sigs:
                    if self.db.add_signal(s):
                        fresh.append(s)
            self.last_ok = datetime.now(timezone.utc)
            if fresh:
                self.fired.emit(fresh)
            self.ticked.emit(self.state())

        def fail(msg):
            self.busy = False
            self.errors = [msg.splitlines()[0]]
            self.ticked.emit(self.state())

        t = Task(job)
        t.signals.done.connect(done)
        t.signals.failed.connect(fail)
        self.task = t
        self.win.pool.start(t)


# ================================================================ экран

class EdgePage(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.setObjectName("page")
        self.win, self.db = win, win.db
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 20)
        root.setSpacing(12)
        root.addLayout(page_header(
            "Слежка и сигналы",
            "Всё на открытых данных блокчейна, но то, что другие не считают: кто покупает раньше роста, кто за кем "
            "стоит, что появилось только что — и оповещение в момент сделки.", "Сигналы и данные"))
        self.tabs = QTabWidget()
        self.tabs.setObjectName("edgeTabs")
        for w, ic, name in [(self._tab_watch(), "bell", "Слежка и сигналы"), (self._tab_smart(), "target", "Умные кошельки"),
                            (self._tab_new(), "star", "Новые токены"), (self._tab_links(), "link", "Связанные кошельки")]:
            self.tabs.addTab(w, icons.icon(ic, theme.MUTED, theme.ACCENT, 16), name)
        self.tabs.setIconSize(QSize(16, 16))
        self.tabs.currentChanged.connect(self._tab_icons)
        self._tab_icons(0)
        root.addWidget(self.tabs, 1)
        self.watcher = Watcher(win)
        self.watcher.fired.connect(self._on_signals)
        self.watcher.ticked.connect(self.watch_state.setText)
        self.reload()
        self.watcher.start()
        self.watch_state.setText(self.watcher.state())

    # ------------------------------------------------------------ 1. слежка
    def _tab_watch(self) -> QWidget:
        w = QWidget()
        L = QVBoxLayout(w)
        L.setContentsMargins(0, 12, 0, 0)
        L.setSpacing(10)
        L.addWidget(label("Добавьте кошельки (кит, «умный» кошелёк, бот) — программа проверяет их каждые 30 секунд "
                          "и сразу сообщает у часов Windows: что купил или продал, сколько, за сколько, и новый ли это "
                          "токен. Задержка — 30–60 секунд после сделки.", "hint", wrap=True))
        bar = QHBoxLayout()
        self.watch_state = label("", "faint", wrap=True)
        bar.addWidget(self.watch_state, 1)
        self.pause_btn = button("", "", self._toggle_watch)
        bar.addWidget(self.pause_btn)
        bar.addWidget(button("＋ Добавить кошелёк", "primary", self._add_wallet))
        L.addLayout(bar)
        L.addWidget(label("Сигналы — сделки кошельков из наблюдения", "section"))
        self.sig = make_table(["Когда (ваше время)", "Как давно", "Кошелёк", "Действие", "Токен", "Количество",
                               "≈ $", "Чем платил / что получил", "Пометка"])
        self.sig.cellDoubleClicked.connect(self._sig_open)
        self.sig.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.sig.customContextMenuRequested.connect(self._sig_menu)
        L.addWidget(with_empty(self.sig, "Сигналов пока нет. Они появятся, как только кошелёк из списка ниже "
                                         "что-то купит или продаст."), 3)
        L.addWidget(label("Кошельки в наблюдении", "section"))
        self.wl = make_table(["Подпись", "Адрес", "Сеть", "Оценка", "Оповещения", "Добавлен"])
        self.wl.cellDoubleClicked.connect(lambda r, _c: self.win.open_wallet(*self._wl_row(r)))
        self.wl.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.wl.customContextMenuRequested.connect(self._wl_menu)
        L.addWidget(with_empty(self.wl, "Список пуст. Нажмите «Добавить кошелёк» или «Следить» у "
                                        "найденного покупателя."), 2)
        L.addWidget(label("Двойной щелчок по сигналу — сделка на blockscan · по кошельку — его покупки · "
                          "правый щелчок — оценить, найти связи, выключить оповещения, удалить.", "faint", wrap=True))
        return w

    def _tab_icons(self, cur: int):
        """Иконка активной вкладки — янтарная, остальные — приглушённые."""
        for i, ic in enumerate(("bell", "target", "star", "link")):
            self.tabs.setTabIcon(i, icons.icon(ic, theme.ACCENT if i == cur else theme.MUTED, size=16))

    def reload(self):
        rows = self.db.wallets()
        self.wl.setRowCount(len(rows))
        for r, w in enumerate(rows):
            try:
                cname = crypto.chain_by_id(w["chain_id"]).name
            except StopIteration:
                cname = str(w["chain_id"])
            on = w["alerts"] is None or w["alerts"]
            verdict = w["smart"] or "не оценён"
            vals = [item(w["label"] or "без подписи", data=(w["address"], w["chain_id"])), item(w["address"], mono=True),
                    item(cname), item(verdict + (f" — {w['score']}" if w["score"] else "")),
                    item("вкл" if on else "выкл"), item((w["added_at"] or "").replace("T", " ")[:16])]
            for c, it in enumerate(vals):
                if c == 3 and w["smart"] in VERDICT_COLOR:
                    it.setForeground(QColor(VERDICT_COLOR[w["smart"]]))
                self.wl.setItem(r, c, it)
        self.wl.resizeColumnsToContents()
        self._fill_signals()
        on = self.watcher_enabled()
        self.pause_btn.setText("Пауза" if on else "Включить слежку")
        self.pause_btn.setIcon(icons.icon("pause" if on else "play", theme.MUTED, theme.TEXT, 16))
        if hasattr(self, "watcher"):
            self.watch_state.setText(self.watcher.state())

    def watcher_enabled(self) -> bool:
        return self.db.get_setting("watch_on", "1") == "1"

    def _fill_signals(self):
        names = {a: lbl for (a, _c), lbl in self.db.watched().items()}
        smart = {r["address"] for r in self.db.wallets() if r["smart"] == "Умный"}
        rows = self.db.signals()
        self.sig.setRowCount(len(rows))
        for r, s in enumerate(rows):
            t = datetime.fromisoformat(s["time"])
            who = (("★ " if s["address"] in smart else "") + (names.get(s["address"]) or short(s["address"])))
            mark = []
            if s["new_token"]:
                mark.append(f"новый токен: {s['pool_age_h']:.0f} ч" if s["pool_age_h"] is not None else "новый токен")
            if s["address"] in smart:
                mark.append("умный кошелёк")
            vals = [item(t.astimezone().strftime("%d.%m.%Y %H:%M:%S"), data=s["hash"]), item(ago(t)),
                    item(who, data=(s["address"], s["chain_id"])),
                    item("▲ купил" if s["side"] == "buy" else "▼ продал"), item(s["token"]),
                    item(finder.fmt(s["amount"]), True), item(finder.fmt(s["usd"]) if s["usd"] else "—", True),
                    item(s["paid"] or ""), item(" · ".join(mark))]
            for c, it in enumerate(vals):
                if c == 3:
                    it.setForeground(QColor(theme.GOOD if s["side"] == "buy" else theme.BAD))
                self.sig.setItem(r, c, it)
        self.sig.resizeColumnsToContents()

    def _wl_row(self, r) -> tuple[str, int]:
        return self.wl.item(r, 0).data(Qt.ItemDataRole.UserRole)

    def _toggle_watch(self):
        on = not self.watcher_enabled()
        self.watcher.set_enabled(on)
        self.reload()

    def _add_wallet(self):
        from PySide6.QtWidgets import QInputDialog
        text, ok = QInputDialog.getText(self, "Следить за кошельком", "Адрес кошелька (0x…):")
        a = (text or "").strip().lower()
        if not ok or not a:
            return
        if not (a.startswith("0x") and len(a) == 42):
            QMessageBox.information(self, APP_NAME, "Адрес должен начинаться с 0x и состоять из 42 символов.")
            return
        names = [n for _, n in FREE_CHAINS]
        name, ok = QInputDialog.getItem(self, "Сеть", "В какой сети следить:", names, 0, False)
        if ok:
            self.win.watch(a, dict((n, c) for c, n in FREE_CHAINS)[name])

    def _wl_menu(self, pos):
        idx = self.wl.indexAt(pos)
        if not idx.isValid():
            return
        a, c = self._wl_row(idx.row())
        row = [w for w in self.db.wallets() if w["address"] == a and w["chain_id"] == c][0]
        on = row["alerts"] is None or row["alerts"]
        m = QMenu(self)
        m.addAction("Открыть покупки", lambda: self.win.open_wallet(a, c))
        m.addAction(icons.icon("target", theme.MUTED), "Оценить: умный ли кошелёк", lambda: self.score_many([a], c))
        m.addAction(icons.icon("link", theme.MUTED), "Найти связанные кошельки", lambda: self.run_links([a], c))
        m.addAction("Выключить оповещения" if on else "Включить оповещения",
                    lambda: (self.db.wallet_set(a, c, alerts=0 if on else 1), self.reload()))
        m.addAction("Копировать адрес", lambda: copy(a))
        m.addSeparator()
        m.addAction("Удалить из наблюдения", lambda: (self.db.delete_wallet(a, c), self.reload()))
        m.exec(self.wl.viewport().mapToGlobal(pos))

    def _sig_open(self, r, _c):
        h = self.sig.item(r, 0).data(Qt.ItemDataRole.UserRole)
        if h:
            open_url(crypto.blockscan_tx_url(h))

    def _sig_menu(self, pos):
        idx = self.sig.indexAt(pos)
        if not idx.isValid():
            return
        a, c = self.sig.item(idx.row(), 2).data(Qt.ItemDataRole.UserRole)
        h = self.sig.item(idx.row(), 0).data(Qt.ItemDataRole.UserRole)
        m = QMenu(self)
        m.addAction("Сделка на blockscan", lambda: open_url(crypto.blockscan_tx_url(h)))
        m.addAction("Покупки этого кошелька", lambda: self.win.open_wallet(a, c))
        m.addSeparator()
        m.addAction("Очистить все сигналы", self._clear_signals)
        m.exec(self.sig.viewport().mapToGlobal(pos))

    def _clear_signals(self):
        if QMessageBox.question(self, APP_NAME, "Удалить все сигналы из списка? Слежка продолжится.") \
                == QMessageBox.StandardButton.Yes:
            self.db.clear_signals()
            self._fill_signals()

    def _on_signals(self, sigs: list):
        self._fill_signals()
        names = {a: lbl for (a, _c), lbl in self.db.watched().items()}
        smart = {r["address"] for r in self.db.wallets() if r["smart"] == "Умный"}
        for s in sigs[-3:]:
            who = names.get(s.address) or short(s.address)
            title = ("★ Умный кошелёк " if s.address in smart else "Кошелёк ") + who
            verb = "купил" if s.side == "buy" else "продал"
            txt = f"{verb} {finder.fmt(s.amount)} {s.token}"
            if s.usd:
                txt += f" (≈ ${finder.fmt(s.usd)})"
            if s.paid:
                txt += f" · {'за' if s.side == 'buy' else 'получил'} {s.paid}"
            if s.new_token:
                txt += f" · новый токен: {s.pool_age_h:.0f} ч"
            self.win.notify(title, txt)
        if len(sigs) > 3:
            self.win.notify("Ещё сигналы", f"И ещё {len(sigs) - 3} — откройте «Слежка и сигналы».")

    # ------------------------------------------------------------ 2. умные кошельки
    def _tab_smart(self) -> QWidget:
        w = QWidget()
        L = QVBoxLayout(w)
        L.setContentsMargins(0, 12, 0, 0)
        L.setSpacing(10)
        L.addWidget(label("«Умный» кошелёк — тот, кто раз за разом покупает до роста. Проверяю по фактам: цена входа — "
                          "сколько он реально заплатил, цена через сутки — по настоящим сделкам в блокчейне. Если через "
                          "сутки токеном уже не торгуют, это считается неудачей. Умный = 60 %+ покупок выросли на 10 %+, "
                          "минимум 4 оценённые покупки.", "hint", wrap=True))
        r1 = QHBoxLayout()
        self.sm_token = QLineEdit()
        self.sm_token.setPlaceholderText("Монета, которая выросла: PEPE, LINK или 0x-контракт")
        self.sm_token.returnPressed.connect(self._discover)
        self.sm_days = QComboBox()
        for d in (7, 14, 30):
            self.sm_days.addItem(f"рост за {d} дн", d)
        self.sm_days.setCurrentIndex(1)
        r1.addWidget(self.sm_token, 1)
        r1.addWidget(self.sm_days)
        r1.addWidget(button("Найти, кто купил до роста", "primary", self._discover))
        L.addLayout(r1)
        r2 = QHBoxLayout()
        self.sm_addr = QLineEdit()
        self.sm_addr.setPlaceholderText("Или проверьте один кошелёк: 0x… (можно несколько через пробел)")
        self.sm_addr.returnPressed.connect(self._score_input)
        self.sm_chain = chain_combo()
        r2.addWidget(self.sm_addr, 1)
        r2.addWidget(self.sm_chain)
        r2.addWidget(button("Оценить", "", self._score_input))
        L.addLayout(r2)
        self.sm_info = label("", "botText", wrap=True)
        self.sm_info.setTextFormat(Qt.TextFormat.RichText)
        L.addWidget(self.sm_info)
        self.sm = make_table(["Кошелёк", "Оценка", "Факты", "Медиана за 24 ч", "Лучший рост за 24 ч",
                              "Последняя покупка", "В наблюдении"])
        self.sm.itemSelectionChanged.connect(self._smart_detail)
        self.sm.cellDoubleClicked.connect(lambda r, _c: self.win.open_wallet(self.sm_scores[r].address,
                                                                             self.sm_scores[r].chain_id))
        L.addWidget(with_empty(self.sm, "Введите монету, которая сильно выросла, — найду кошельки, купившие её "
                                        "перед ростом, и проверю, повторяют ли они это на других монетах."), 2)
        acts = QHBoxLayout()
        acts.addWidget(button("🔔 Следить за всеми «умными»", "primary", self._watch_smart))
        acts.addWidget(button("🔔 Следить за выбранным", "", self._watch_selected))
        acts.addWidget(button("🔗 Связи между ними", "", lambda: self.run_links(
            [s.address for s in self.sm_scores], self.sm_scores[0].chain_id) if self.sm_scores else None))
        acts.addWidget(button("Excel", "", lambda: self.win.export(self.sm, "умные_кошельки")))
        acts.addStretch(1)
        L.addLayout(acts)
        L.addWidget(label("Покупки выбранного кошелька и что было с ценой:", "section"))
        self.sm_det = make_table(["Токен", "Купил (ваше время)", "Количество", "Заплатил", "Цена покупки $",
                                  "Через 24 ч", "Максимум за 24 ч", "Сейчас", "Пояснение"])
        self.sm_det.cellDoubleClicked.connect(self._smart_tx)
        L.addWidget(self.sm_det, 2)
        L.addWidget(label("Прошлые результаты не обещают будущих: это статистика по открытым данным, а не инсайд. "
                          "Двойной щелчок по покупке — сама сделка на blockscan.", "faint", wrap=True))
        self.sm_scores: list[edge.Score] = []
        return w

    def _discover(self):
        q = self.sm_token.text().strip()
        key = self.db.get_setting("etherscan_key")
        if not q:
            return
        if not key:
            self.win.explorer(1)
            return
        days = self.sm_days.currentData()
        self.tabs.setCurrentIndex(1)
        self.sm_info.setText(f"● Ищу самый сильный рост {q} за {days} дн, покупателей перед ним и проверяю их "
                             "историю. Это займёт несколько минут.")

        def done(d: edge.Discovery):
            a, b = d.window
            self.sm_info.setText(
                f"<b>{d.token.symbol}</b>: самый сильный рост — <b>+{d.pump_pct * 100:.0f} %</b> за сутки начиная с "
                f"<b>{d.pump_from.astimezone():%d.%m.%Y %H:%M}</b> (ваше время). Покупатели с "
                f"{a.astimezone():%d.%m %H:%M} до {b.astimezone():%H:%M}: {len(d.buyers)}, проверил историю "
                f"{len(d.scores)} крупнейших. Умных: <b>{sum(s.smart for s in d.scores)}</b>."
                + (f"<br><span style='color:{theme.WARN}'>{d.note}</span>" if d.note else ""))
            self._show_scores(d.scores)

        self.win.run(lambda progress: edge.discover(key, q, progress, days), done, "Умные кошельки",
                     on_fail=lambda m: self.sm_info.setText(f"<span style='color:{theme.BAD}'>{m.splitlines()[0]}</span>"))

    def _score_input(self):
        addrs = [x.lower() for x in self.sm_addr.text().replace(",", " ").split() if x.lower().startswith("0x")
                 and len(x) == 42]
        if not addrs:
            QMessageBox.information(self, APP_NAME, "Вставьте адрес кошелька: 0x и ещё 40 символов.")
            return
        self.score_many(addrs, self.sm_chain.currentData())

    def score_many(self, addrs: list[str], chain_id: int):
        key = self.db.get_setting("etherscan_key")
        if not key:
            self.win.explorer(chain_id)
            return
        self.win.go_edge(1)
        addrs = list(dict.fromkeys(a.lower() for a in addrs))[:25]
        self.sm_info.setText(f"● Проверяю {len(addrs)} кошел. по их прошлым покупкам…")

        def job(progress):
            ex = crypto.Explorer(key, chain_id)
            out = []
            for i, a in enumerate(addrs, 1):
                progress(i, len(addrs), f"Кошелёк {i} из {len(addrs)}…")
                try:
                    out.append(edge.score_wallet(ex, chain_id, a))
                except crypto.ApiError as e:
                    out.append(edge.Score(a, chain_id, verdict="Ошибка", text=str(e)[:120]))
            return out

        def done(scores):
            n = sum(s.smart for s in scores)
            self.sm_info.setText(f"Проверено кошельков: {len(scores)}. Умных: <b>{n}</b>.")
            self._show_scores(scores)

        def fail(m):
            self.sm_info.setText(f"<span style='color:{theme.BAD}'>Не получилось: {m.splitlines()[0]}</span>")
            self.sm_info.setToolTip(m)

        self.win.run(job, done, "Оценка кошельков", on_fail=fail)

    def _show_scores(self, scores: list[edge.Score]):
        self.sm_scores = scores
        watched = self.db.watched()
        for s in scores:                     # оценку запоминаем у кошельков из наблюдения
            if (s.address, s.chain_id) in watched and s.verdict != "Ошибка":
                self.db.wallet_set(s.address, s.chain_id, smart=s.verdict,
                                   score=f"{s.hits} из {s.judged}" if s.judged else "")
        self.sm.setRowCount(len(scores))
        for r, s in enumerate(scores):
            peaks = [b.peak for b in s.buys if b.peak is not None]
            last = max((b.trade.time for b in s.buys), default=None)
            v = item(("★ " if s.smart else "") + s.verdict)
            v.setForeground(QColor(VERDICT_COLOR.get(s.verdict, theme.MUTED)))
            vals = [item(s.address, mono=True), v, item(s.text), item(pct(s.median), True),
                    item(pct(max(peaks)) if peaks else "—", True),
                    item(f"{last.astimezone():%d.%m.%Y} ({ago(last)})" if last else "—"),
                    item("да" if (s.address, s.chain_id) in watched else "")]
            for c, it in enumerate(vals):
                self.sm.setItem(r, c, it)
        fit(self.sm, len(scores))
        self.sm.setColumnWidth(2, 420)
        if scores:
            self.sm.selectRow(0)
        self.reload()

    def _smart_detail(self):
        rows = {i.row() for i in self.sm.selectedIndexes()}
        if not rows:
            return
        s = self.sm_scores[min(rows)]
        self.sm_det.setRowCount(len(s.buys))
        for r, b in enumerate(s.buys):
            res = b.ret24
            it_res = item(pct(res), True)
            if res is not None:
                it_res.setForeground(QColor(theme.GOOD if res >= edge.HIT else theme.BAD if res < 0 else theme.MUTED))
            vals = [item(b.trade.token, data=b.trade.hash), item(b.trade.time.astimezone().strftime("%d.%m.%Y %H:%M")),
                    item(finder.fmt(b.trade.amount), True), item(b.trade.paid),
                    item(finder.fmt(b.price_buy) if b.price_buy else "—", True), it_res, item(pct(b.peak), True),
                    item(pct(b.price_now / b.price_buy - 1) if b.price_buy and b.price_now else "—", True),
                    item(b.note)]
            for c, it in enumerate(vals):
                self.sm_det.setItem(r, c, it)
        self.sm_det.resizeColumnsToContents()

    def _smart_tx(self, r, _c):
        h = self.sm_det.item(r, 0).data(Qt.ItemDataRole.UserRole)
        if h:
            open_url(crypto.blockscan_tx_url(h))

    def _watch_smart(self):
        smart = [s for s in self.sm_scores if s.smart]
        if not smart:
            QMessageBox.information(self, APP_NAME, "В списке нет кошельков с оценкой «Умный».")
            return
        for s in smart:
            self.db.save_wallet(s.address, s.chain_id, "умный")
            self.db.wallet_set(s.address, s.chain_id, smart=s.verdict, score=f"{s.hits} из {s.judged}", alerts=1)
        self._show_scores(self.sm_scores)
        self.win.status(f"В наблюдение добавлено умных кошельков: {len(smart)} — оповещу об их сделках.")
        self.watcher.start()

    def _watch_selected(self):
        rows = sorted({i.row() for i in self.sm.selectedIndexes()})
        for r in rows:
            s = self.sm_scores[r]
            self.db.save_wallet(s.address, s.chain_id, "умный" if s.smart else "")
            if s.verdict != "Ошибка":
                self.db.wallet_set(s.address, s.chain_id, smart=s.verdict,
                                   score=f"{s.hits} из {s.judged}" if s.judged else "", alerts=1)
        if rows:
            self._show_scores(self.sm_scores)
            self.win.status(f"В наблюдение добавлено: {len(rows)}")
            self.watcher.start()

    # ------------------------------------------------------------ 3. новые токены
    def _tab_new(self) -> QWidget:
        w = QWidget()
        L = QVBoxLayout(w)
        L.setContentsMargins(0, 12, 0, 0)
        L.setSpacing(10)
        L.addWidget(label("Токены, у которых пул появился только что. Для каждого: кто создал и сколько у него "
                          "токенов, открыт ли код, первые покупатели — и есть ли среди них ваши кошельки из "
                          "наблюдения (★). Пометки — это факты, а не советы: решение за вами.", "hint", wrap=True))
        r = QHBoxLayout()
        self.nt_chain = chain_combo()
        self.nt_min = QComboBox()
        for v in (10_000, 20_000, 50_000, 100_000):
            self.nt_min.addItem(f"ликвидность от ${v:,}".replace(",", " "), v)
        self.nt_min.setCurrentIndex(1)
        r.addWidget(self.nt_chain)
        r.addWidget(self.nt_min)
        r.addWidget(button("Найти новые токены", "primary", self._new_tokens))
        r.addStretch(1)
        L.addLayout(r)
        self.nt_info = label("", "faint", wrap=True)
        L.addWidget(self.nt_info)
        self.nt = make_table(["Токен", "Пулу", "Ликвидность $", "Объём за 1 ч $", "Покупок / продаж за 1 ч",
                              "Цена за 1 ч", "У создателя", "Код", "Пометки"])
        self.nt.itemSelectionChanged.connect(self._nt_detail)
        L.addWidget(with_empty(self.nt, "Нажмите «Найти новые токены»."), 3)
        L.addWidget(label("Первые покупатели выбранного токена:", "section"))
        self.nt_b = make_table(["№", "Покупатель", "Количество", "Купил (ваше время)", "Через сколько после запуска",
                                "Оценка"])
        self.nt_b.cellDoubleClicked.connect(lambda r_, _c: self.win.open_wallet(
            self.nt_b.item(r_, 1).text(), self.nt_cur_chain))
        L.addWidget(self.nt_b, 2)
        acts = QHBoxLayout()
        acts.addWidget(button("🧠 Оценить первых покупателей", "", lambda: self._nt_buyers_action("score")))
        acts.addWidget(button("🔗 Связаны ли первые покупатели", "", lambda: self._nt_buyers_action("links")))
        acts.addWidget(button("Токен на GeckoTerminal", "", self._nt_open))
        acts.addStretch(1)
        L.addLayout(acts)
        self.nt_tokens: list[edge.NewToken] = []
        self.nt_cur_chain = 1
        return w

    def _new_tokens(self):
        key = self.db.get_setting("etherscan_key")
        chain_id, min_res = self.nt_chain.currentData(), self.nt_min.currentData()
        if not key:
            self.win.explorer(chain_id)
            return
        watched = {a: lbl for (a, c), lbl in self.db.watched().items() if c == chain_id}
        self.nt_info.setText("● Загружаю новые пулы и проверяю каждый токен…")

        def job(progress):
            toks = edge.new_tokens(chain_id, min_res)[:20]
            ex = crypto.Explorer(key, chain_id)
            for i, t in enumerate(toks, 1):
                progress(i, len(toks), f"Проверяю {t.symbol} ({i}/{len(toks)})…")
                edge.inspect_token(ex, chain_id, t, watched)
            return toks

        def done(toks):
            self.nt_tokens, self.nt_cur_chain = toks, chain_id
            star = sum(1 for t in toks if any(f.startswith("★") for f in t.flags))
            self.nt_info.setText(f"Новых токенов с ликвидностью от ${min_res:,}: {len(toks)}".replace(",", " ")
                                 + (f" · с вашими кошельками среди первых покупателей: {star}" if star else "")
                                 + f" · обновлено {datetime.now():%H:%M:%S}")
            self.nt.setRowCount(len(toks))
            for r, t in enumerate(toks):
                age = (datetime.now(timezone.utc) - t.created).total_seconds() / 3600
                vals = [item(f"{t.symbol} — {t.name}"[:40]), item(f"{age:.1f} ч" if age < 48 else f"{age / 24:.0f} дн"),
                        item(finder.fmt(t.reserve), True), item(finder.fmt(t.vol1h), True),
                        item(f"{t.buys1h} / {t.sells1h}"), item(f"{t.change1h:+.1f} %" if t.change1h is not None else "—"),
                        item(f"{t.creator_pct:.1f} %" if t.creator_pct is not None else "—"),
                        item({True: "открыт", False: "закрыт", None: "?"}[t.verified]), item(" · ".join(t.flags))]
                for c, it in enumerate(vals):
                    if any(f.startswith("★") for f in t.flags):
                        it.setForeground(QColor(theme.WARN))
                    self.nt.setItem(r, c, it)
            fit(self.nt, len(toks), 460)
            self.nt.setColumnWidth(8, 520)
            if toks:
                self.nt.selectRow(0)

        self.win.run(job, done, "Новые токены",
                     on_fail=lambda m: self.nt_info.setText(f"<span style='color:{theme.BAD}'>{m.splitlines()[0]}</span>"))

    def _nt_selected(self) -> edge.NewToken | None:
        rows = {i.row() for i in self.nt.selectedIndexes()}
        return self.nt_tokens[min(rows)] if rows and self.nt_tokens else None

    def _nt_detail(self):
        t = self._nt_selected()
        if not t:
            return
        watched = {a for (a, c) in self.db.watched() if c == self.nt_cur_chain}
        smart = {r["address"]: r["smart"] for r in self.db.wallets()}
        self.nt_b.setRowCount(len(t.first_buyers))
        for r, (a, v, when) in enumerate(t.first_buyers):
            mins = (when - t.created).total_seconds() / 60
            vals = [item(r + 1, True), item(a, mono=True), item(finder.fmt(v), True),
                    item(when.astimezone().strftime("%d.%m.%Y %H:%M:%S")),
                    item(f"{mins:.0f} мин" if mins >= 0 else "до появления пула"),
                    item(("★ " if a in watched else "") + (smart.get(a) or ("в наблюдении" if a in watched else "")))]
            for c, it in enumerate(vals):
                self.nt_b.setItem(r, c, it)
        self.nt_b.resizeColumnsToContents()

    def _nt_buyers_action(self, what: str):
        t = self._nt_selected()
        if not t or not t.first_buyers:
            QMessageBox.information(self, APP_NAME, "Выберите токен в таблице выше.")
            return
        addrs = [a for a, _, _ in t.first_buyers]
        if what == "score":
            self.score_many(addrs, self.nt_cur_chain)
        else:
            self.run_links(addrs, self.nt_cur_chain)

    def _nt_open(self):
        t = self._nt_selected()
        if t:
            open_url(f"https://www.geckoterminal.com/{crypto.GECKO_NET[self.nt_cur_chain]}/pools/{t.pool}")

    # ------------------------------------------------------------ 4. связанные кошельки
    def _tab_links(self) -> QWidget:
        w = QWidget()
        L = QVBoxLayout(w)
        L.setContentsMargins(0, 12, 0, 0)
        L.setSpacing(10)
        L.addWidget(label("Один адрес — найду другие кошельки, вероятно, того же владельца (их пополнял тот же "
                          "частный источник, или он сам создал и пополнил их). Несколько адресов — проверю, связаны "
                          "ли они между собой. Общий источник-биржа связью НЕ считается: через биржу пополняются "
                          "миллионы чужих людей.", "hint", wrap=True))
        r = QHBoxLayout()
        self.ln_in = QPlainTextEdit()
        self.ln_in.setPlaceholderText("0x… — по одному адресу в строке")
        self.ln_in.setFixedHeight(90)
        col = QVBoxLayout()
        self.ln_chain = chain_combo()
        col.addWidget(self.ln_chain)
        col.addWidget(button("Найти связи", "primary", self._links_input))
        col.addStretch(1)
        r.addWidget(self.ln_in, 1)
        r.addLayout(col)
        L.addLayout(r)
        self.ln_info = label("", "botText", wrap=True)
        self.ln_info.setTextFormat(Qt.TextFormat.RichText)
        L.addWidget(self.ln_info)
        self.ln = make_table(["Группа", "Кошелёк", "Как связан", "Когда", "Сумма ETH"])
        self.ln.cellDoubleClicked.connect(lambda r_, _c: self.win.open_wallet(self.ln.item(r_, 1).text(),
                                                                              self.ln_cur_chain))
        L.addWidget(with_empty(self.ln, "Вставьте адреса и нажмите «Найти связи». Можно и из других разделов: "
                                        "кнопка «Связи…» у покупателей и умных кошельков."), 1)
        acts = QHBoxLayout()
        acts.addWidget(button("🔔 Следить за всеми найденными", "", self._links_watch))
        acts.addWidget(button("🧠 Оценить найденных", "", lambda: self.score_many(
            [self.ln.item(i, 1).text() for i in range(self.ln.rowCount())], self.ln_cur_chain)))
        acts.addWidget(button("Excel", "", lambda: self.win.export(self.ln, "связанные_кошельки")))
        acts.addStretch(1)
        L.addLayout(acts)
        L.addWidget(label("Связь — это факт из блокчейна (кто кого пополнял, кто кому переводил), а не доказательство "
                          "одного владельца: так же поступают, например, семья или компания.", "faint", wrap=True))
        self.ln_cur_chain = 1
        return w

    def _links_input(self):
        addrs = [x.strip().lower() for x in self.ln_in.toPlainText().replace(",", " ").split()
                 if x.strip().lower().startswith("0x") and len(x.strip()) == 42]
        if not addrs:
            QMessageBox.information(self, APP_NAME, "Вставьте хотя бы один адрес: 0x и ещё 40 символов.")
            return
        self.run_links(addrs, self.ln_chain.currentData())

    def run_links(self, addrs: list[str], chain_id: int):
        key = self.db.get_setting("etherscan_key")
        if not key:
            self.win.explorer(chain_id)
            return
        addrs = list(dict.fromkeys(a.lower() for a in addrs))[:30]
        self.win.go_edge(3)
        self.ln_in.setPlainText("\n".join(addrs))
        self.ln_chain.setCurrentIndex(max(0, self.ln_chain.findData(chain_id)))
        self.ln_cur_chain = chain_id
        self.ln_info.setText("● Проверяю, откуда приходили деньги и кто кому переводил…")
        if len(addrs) == 1:
            def job(progress):
                ex = crypto.Explorer(key, chain_id)
                return edge.linked_wallets(ex, chain_id, addrs[0], progress)

            def done(res):
                found, notes = res
                self.ln_info.setText(
                    (f"Найдено кошельков, вероятно связанных с {short(addrs[0])}: <b>{len(found)}</b>." if found else
                     f"Связанных кошельков у {short(addrs[0])} не найдено.")
                    + ("<br><span style='color:%s'>%s</span>" % (theme.MUTED, " ".join(notes)) if notes else ""))
                self.ln.setRowCount(len(found))
                for r, x in enumerate(found):
                    vals = [item(1, True), item(x.address, mono=True), item(x.relation),
                            item(x.when.astimezone().strftime("%d.%m.%Y") if x.when else ""),
                            item(finder.fmt(x.amount), True)]
                    for c, it in enumerate(vals):
                        self.ln.setItem(r, c, it)
                fit(self.ln, len(found))
        else:
            def job(progress):
                ex = crypto.Explorer(key, chain_id)
                return edge.cluster(ex, chain_id, addrs, progress)

            def done(cl: edge.Clusters):
                in_groups = sum(len(g) for g in cl.groups)
                txt = (f"Из {len(addrs)} кошельков связаны между собой: <b>{in_groups}</b>, групп: <b>{len(cl.groups)}</b>."
                       if cl.groups else f"Связей между {len(addrs)} кошельками не найдено — похоже на разных людей.")
                if cl.skipped:
                    txt += ("<br><span style='color:%s'>Общие источники, которые не считаю связью: %s</span>"
                            % (theme.MUTED, "; ".join(x[:90] for x in cl.skipped[:4])))
                self.ln_info.setText(txt)
                rows = []
                for gi, g in enumerate(cl.groups, 1):
                    for a in g:
                        reasons = []
                        for ln in cl.links:
                            if a not in (ln.a, ln.b):
                                continue
                            r_ = ln.why if ln.why.startswith("первые деньги") else (
                                f"{short(ln.a)} {ln.why} → {short(ln.b)}")
                            if r_ not in reasons:
                                reasons.append(r_)
                        rows.append((gi, a, " · ".join(reasons)))
                self.ln.setRowCount(len(rows))
                for r, (gi, a, why) in enumerate(rows):
                    for c, it in enumerate([item(gi, True), item(a, mono=True), item(why), item(""), item("")]):
                        self.ln.setItem(r, c, it)
                fit(self.ln, len(rows))
                self.ln.setColumnWidth(2, 560)

        self.win.run(job, done, "Связанные кошельки",
                     on_fail=lambda m: self.ln_info.setText(f"<span style='color:{theme.BAD}'>{m.splitlines()[0]}</span>"))

    def _links_watch(self):
        n = 0
        for r in range(self.ln.rowCount()):
            self.db.save_wallet(self.ln.item(r, 1).text(), self.ln_cur_chain, f"связь · группа {self.ln.item(r, 0).text()}")
            n += 1
        if n:
            self.reload()
            self.watcher.start()
            self.win.status(f"В наблюдение добавлено: {n}")
