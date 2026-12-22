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
VERDICT_COLOR = {"Smart": theme.GOOD, "Average": theme.MUTED, "Mostly losing": theme.BAD, "Not enough data": theme.FAINT}
# scores saved by the earlier Russian version of the app
LEGACY = {"Умный": "Smart", "Средне": "Average", "Чаще в минус": "Mostly losing", "Мало данных": "Not enough data",
          "умный": "smart"}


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
            return "Watching is paused."
        if not self.db.get_setting("etherscan_key"):
            return "No Etherscan key — watching is off (see Settings)."
        if not n:
            return "Watching is on, but there is nothing to watch: add a wallet."
        last = f" · last check {self.last_ok.astimezone():%H:%M:%S}" if self.last_ok else ""
        err = f" · error: {self.errors[-1][:80]}" if self.errors else ""
        return f"Watching wallets: {n}, checking every {POLL_SEC} s{last}{err}"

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
            "Watch and signals",
            "All from public blockchain data, but what others don't compute: who buys before a rise, who is behind whom, "
            "what just launched — and an alert the moment a trade happens.", "Signals and data"))
        self.tabs = QTabWidget()
        self.tabs.setObjectName("edgeTabs")
        for w, ic, name in [(self._tab_watch(), "bell", "Alerts"), (self._tab_smart(), "target", "Smart wallets"),
                            (self._tab_new(), "star", "New tokens"), (self._tab_links(), "link", "Linked wallets")]:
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
        L.addWidget(label("Add wallets (a whale, a smart wallet, a bot) — the app checks them every 30 seconds "
                          "and shows a Windows notification right away: what was bought or sold, how much, for how much, and whether "
                          "the token is new. Delay: 30–60 seconds after the trade.", "hint", wrap=True))
        bar = QHBoxLayout()
        self.watch_state = label("", "faint", wrap=True)
        bar.addWidget(self.watch_state, 1)
        self.pause_btn = button("", "", self._toggle_watch)
        bar.addWidget(self.pause_btn)
        bar.addWidget(button("＋ Add wallet", "primary", self._add_wallet))
        L.addLayout(bar)
        L.addWidget(label("Signals — trades by watched wallets", "section"))
        self.sig = make_table(["When (your time)", "How long ago", "Wallet", "Action", "Token", "Amount",
                               "≈ $", "Paid with / received", "Note"])
        self.sig.cellDoubleClicked.connect(self._sig_open)
        self.sig.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.sig.customContextMenuRequested.connect(self._sig_menu)
        L.addWidget(with_empty(self.sig, "No signals yet. They appear as soon as a wallet in the list below "
                                         "buys or sells something."), 3)
        L.addWidget(label("Watched wallets", "section"))
        self.wl = make_table(["Label", "Address", "Network", "Score", "Alerts", "Added"])
        self.wl.cellDoubleClicked.connect(lambda r, _c: self.win.open_wallet(*self._wl_row(r)))
        self.wl.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.wl.customContextMenuRequested.connect(self._wl_menu)
        L.addWidget(with_empty(self.wl, "The list is empty. Click Add wallet, or Watch on "
                                        "a buyer you found."), 2)
        L.addWidget(label("Double-click a signal to open the trade on blockscan · a wallet to see its buys · "
                          "right-click to score, find links, mute alerts or remove.", "faint", wrap=True))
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
            verdict = LEGACY.get(w["smart"], w["smart"]) or "not scored"
            vals = [item(w["label"] or "no label", data=(w["address"], w["chain_id"])), item(w["address"], mono=True),
                    item(cname), item(verdict + (f" — {w['score']}" if w["score"] else "")),
                    item("on" if on else "off"), item((w["added_at"] or "").replace("T", " ")[:16])]
            for c, it in enumerate(vals):
                if c == 3 and verdict in VERDICT_COLOR:
                    it.setForeground(QColor(VERDICT_COLOR[verdict]))
                self.wl.setItem(r, c, it)
        self.wl.resizeColumnsToContents()
        self._fill_signals()
        on = self.watcher_enabled()
        self.pause_btn.setText("Pause" if on else "Resume watching")
        self.pause_btn.setIcon(icons.icon("pause" if on else "play", theme.MUTED, theme.TEXT, 16))
        if hasattr(self, "watcher"):
            self.watch_state.setText(self.watcher.state())

    def watcher_enabled(self) -> bool:
        return self.db.get_setting("watch_on", "1") == "1"

    def _fill_signals(self):
        names = {a: lbl for (a, _c), lbl in self.db.watched().items()}
        smart = {r["address"] for r in self.db.wallets() if r["smart"] in ("Smart", "Умный")}
        rows = self.db.signals()
        self.sig.setRowCount(len(rows))
        for r, s in enumerate(rows):
            t = datetime.fromisoformat(s["time"])
            who = (("★ " if s["address"] in smart else "") + (names.get(s["address"]) or short(s["address"])))
            mark = []
            if s["new_token"]:
                mark.append(f"new token: {s['pool_age_h']:.0f} h" if s["pool_age_h"] is not None else "new token")
            if s["address"] in smart:
                mark.append("smart wallet")
            vals = [item(t.astimezone().strftime("%d.%m.%Y %H:%M:%S"), data=s["hash"]), item(ago(t)),
                    item(who, data=(s["address"], s["chain_id"])),
                    item("▲ bought" if s["side"] == "buy" else "▼ sold"), item(s["token"]),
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
        text, ok = QInputDialog.getText(self, "Watch a wallet", "Wallet address (0x…):")
        a = (text or "").strip().lower()
        if not ok or not a:
            return
        if not (a.startswith("0x") and len(a) == 42):
            QMessageBox.information(self, APP_NAME, "The address must start with 0x and be 42 characters long.")
            return
        names = [n for _, n in FREE_CHAINS]
        name, ok = QInputDialog.getItem(self, "Network", "Network to watch:", names, 0, False)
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
        m.addAction("Open buys", lambda: self.win.open_wallet(a, c))
        m.addAction(icons.icon("target", theme.MUTED), "Score: is it a smart wallet", lambda: self.score_many([a], c))
        m.addAction(icons.icon("link", theme.MUTED), "Find linked wallets", lambda: self.run_links([a], c))
        m.addAction("Mute alerts" if on else "Unmute alerts",
                    lambda: (self.db.wallet_set(a, c, alerts=0 if on else 1), self.reload()))
        m.addAction("Copy address", lambda: copy(a))
        m.addSeparator()
        m.addAction("Stop watching", lambda: (self.db.delete_wallet(a, c), self.reload()))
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
        m.addAction("Trade on blockscan", lambda: open_url(crypto.blockscan_tx_url(h)))
        m.addAction("This wallet's buys", lambda: self.win.open_wallet(a, c))
        m.addSeparator()
        m.addAction("Clear all signals", self._clear_signals)
        m.exec(self.sig.viewport().mapToGlobal(pos))

    def _clear_signals(self):
        if QMessageBox.question(self, APP_NAME, "Remove all signals from the list? Watching will continue.") \
                == QMessageBox.StandardButton.Yes:
            self.db.clear_signals()
            self._fill_signals()

    def _on_signals(self, sigs: list):
        self._fill_signals()
        names = {a: lbl for (a, _c), lbl in self.db.watched().items()}
        smart = {r["address"] for r in self.db.wallets() if r["smart"] in ("Smart", "Умный")}
        for s in sigs[-3:]:
            who = names.get(s.address) or short(s.address)
            title = ("★ Smart wallet " if s.address in smart else "Wallet ") + who
            verb = "bought" if s.side == "buy" else "sold"
            txt = f"{verb} {finder.fmt(s.amount)} {s.token}"
            if s.usd:
                txt += f" (≈ ${finder.fmt(s.usd)})"
            if s.paid:
                txt += f" · {'for' if s.side == 'buy' else 'got'} {s.paid}"
            if s.new_token:
                txt += f" · new token: {s.pool_age_h:.0f} h"
            self.win.notify(title, txt)
        if len(sigs) > 3:
            self.win.notify("More signals", f"And {len(sigs) - 3} more — open Watch and signals.")

    # ------------------------------------------------------------ 2. умные кошельки
    def _tab_smart(self) -> QWidget:
        w = QWidget()
        L = QVBoxLayout(w)
        L.setContentsMargins(0, 12, 0, 0)
        L.setSpacing(10)
        L.addWidget(label("A smart wallet is one that buys before a rise again and again. Checked on facts: the entry price is "
                          "what it actually paid, the price 24 h later comes from real on-chain trades. If a token stops "
                          "trading within 24 h, it counts as a loss. Smart = 60%+ of buys rose 10%+, "
                          "with at least 4 scored buys.", "hint", wrap=True))
        r1 = QHBoxLayout()
        self.sm_token = QLineEdit()
        self.sm_token.setPlaceholderText("A coin that went up: PEPE, LINK or a 0x contract")
        self.sm_token.returnPressed.connect(self._discover)
        self.sm_days = QComboBox()
        for d in (7, 14, 30):
            self.sm_days.addItem(f"rise over {d} days", d)
        self.sm_days.setCurrentIndex(1)
        r1.addWidget(self.sm_token, 1)
        r1.addWidget(self.sm_days)
        r1.addWidget(button("Find who bought before the rise", "primary", self._discover))
        L.addLayout(r1)
        r2 = QHBoxLayout()
        self.sm_addr = QLineEdit()
        self.sm_addr.setPlaceholderText("Or check a wallet: 0x… (several separated by spaces)")
        self.sm_addr.returnPressed.connect(self._score_input)
        self.sm_chain = chain_combo()
        r2.addWidget(self.sm_addr, 1)
        r2.addWidget(self.sm_chain)
        r2.addWidget(button("Score", "", self._score_input))
        L.addLayout(r2)
        self.sm_info = label("", "botText", wrap=True)
        self.sm_info.setTextFormat(Qt.TextFormat.RichText)
        L.addWidget(self.sm_info)
        self.sm = make_table(["Wallet", "Score", "Facts", "Median 24 h", "Best 24 h rise",
                              "Last buy", "Watched"])
        self.sm.itemSelectionChanged.connect(self._smart_detail)
        self.sm.cellDoubleClicked.connect(lambda r, _c: self.win.open_wallet(self.sm_scores[r].address,
                                                                             self.sm_scores[r].chain_id))
        L.addWidget(with_empty(self.sm, "Enter a coin that rose sharply — I'll find wallets that bought it "
                                        "before the rise and check whether they repeat it on other coins."), 2)
        acts = QHBoxLayout()
        acts.addWidget(button("🔔 Watch all smart wallets", "primary", self._watch_smart))
        acts.addWidget(button("🔔 Watch selected", "", self._watch_selected))
        acts.addWidget(button("🔗 Links between them", "", lambda: self.run_links(
            [s.address for s in self.sm_scores], self.sm_scores[0].chain_id) if self.sm_scores else None))
        acts.addWidget(button("Excel", "", lambda: self.win.export(self.sm, "smart_wallets")))
        acts.addStretch(1)
        L.addLayout(acts)
        L.addWidget(label("Buys of the selected wallet and what the price did:", "section"))
        self.sm_det = make_table(["Token", "Bought (your time)", "Amount", "Paid", "Buy price $",
                                  "After 24 h", "24 h high", "Now", "Notes"])
        self.sm_det.cellDoubleClicked.connect(self._smart_tx)
        L.addWidget(self.sm_det, 2)
        L.addWidget(label("Past results don't guarantee future ones: these are statistics on public data, not inside information. "
                          "Double-click a buy to open the trade on blockscan.", "faint", wrap=True))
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
        self.sm_info.setText(f"● Looking for the strongest rise of {q} over {days} days, the buyers before it, and checking their "
                             "history. This takes a few minutes.")

        def done(d: edge.Discovery):
            a, b = d.window
            self.sm_info.setText(
                f"<b>{d.token.symbol}</b>: strongest rise — <b>+{d.pump_pct * 100:.0f}%</b> in 24 h starting "
                f"<b>{d.pump_from.astimezone():%d.%m.%Y %H:%M}</b> (your time). Buyers from "
                f"{a.astimezone():%d.%m %H:%M} to {b.astimezone():%H:%M}: {len(d.buyers)}, checked the history of the "
                f"{len(d.scores)} largest. Smart: <b>{sum(s.smart for s in d.scores)}</b>."
                + (f"<br><span style='color:{theme.WARN}'>{d.note}</span>" if d.note else ""))
            self._show_scores(d.scores)

        self.win.run(lambda progress: edge.discover(key, q, progress, days), done, "Smart wallets",
                     on_fail=lambda m: self.sm_info.setText(f"<span style='color:{theme.BAD}'>{m.splitlines()[0]}</span>"))

    def _score_input(self):
        addrs = [x.lower() for x in self.sm_addr.text().replace(",", " ").split() if x.lower().startswith("0x")
                 and len(x) == 42]
        if not addrs:
            QMessageBox.information(self, APP_NAME, "Paste a wallet address: 0x plus 40 characters.")
            return
        self.score_many(addrs, self.sm_chain.currentData())

    def score_many(self, addrs: list[str], chain_id: int):
        key = self.db.get_setting("etherscan_key")
        if not key:
            self.win.explorer(chain_id)
            return
        self.win.go_edge(1)
        addrs = list(dict.fromkeys(a.lower() for a in addrs))[:25]
        self.sm_info.setText(f"● Checking {len(addrs)} wallets by their past buys…")

        def job(progress):
            ex = crypto.Explorer(key, chain_id)
            out = []
            for i, a in enumerate(addrs, 1):
                progress(i, len(addrs), f"Wallet {i} of {len(addrs)}…")
                try:
                    out.append(edge.score_wallet(ex, chain_id, a))
                except crypto.ApiError as e:
                    out.append(edge.Score(a, chain_id, verdict="Error", text=str(e)[:120]))
            return out

        def done(scores):
            n = sum(s.smart for s in scores)
            self.sm_info.setText(f"Wallets checked: {len(scores)}. Smart: <b>{n}</b>.")
            self._show_scores(scores)

        def fail(m):
            self.sm_info.setText(f"<span style='color:{theme.BAD}'>Didn't work: {m.splitlines()[0]}</span>")
            self.sm_info.setToolTip(m)

        self.win.run(job, done, "Wallet scoring", on_fail=fail)

    def _show_scores(self, scores: list[edge.Score]):
        self.sm_scores = scores
        watched = self.db.watched()
        for s in scores:                     # оценку запоминаем у кошельков из наблюдения
            if (s.address, s.chain_id) in watched and s.verdict != "Error":
                self.db.wallet_set(s.address, s.chain_id, smart=s.verdict,
                                   score=f"{s.hits} of {s.judged}" if s.judged else "")
        self.sm.setRowCount(len(scores))
        for r, s in enumerate(scores):
            peaks = [b.peak for b in s.buys if b.peak is not None]
            last = max((b.trade.time for b in s.buys), default=None)
            v = item(("★ " if s.smart else "") + s.verdict)
            v.setForeground(QColor(VERDICT_COLOR.get(s.verdict, theme.MUTED)))
            vals = [item(s.address, mono=True), v, item(s.text), item(pct(s.median), True),
                    item(pct(max(peaks)) if peaks else "—", True),
                    item(f"{last.astimezone():%d.%m.%Y} ({ago(last)})" if last else "—"),
                    item("yes" if (s.address, s.chain_id) in watched else "")]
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
            QMessageBox.information(self, APP_NAME, "No wallets scored Smart in the list.")
            return
        for s in smart:
            self.db.save_wallet(s.address, s.chain_id, "smart")
            self.db.wallet_set(s.address, s.chain_id, smart=s.verdict, score=f"{s.hits} of {s.judged}", alerts=1)
        self._show_scores(self.sm_scores)
        self.win.status(f"Smart wallets added to watch: {len(smart)} — you'll get alerts on their trades.")
        self.watcher.start()

    def _watch_selected(self):
        rows = sorted({i.row() for i in self.sm.selectedIndexes()})
        for r in rows:
            s = self.sm_scores[r]
            self.db.save_wallet(s.address, s.chain_id, "smart" if s.smart else "")
            if s.verdict != "Error":
                self.db.wallet_set(s.address, s.chain_id, smart=s.verdict,
                                   score=f"{s.hits} of {s.judged}" if s.judged else "", alerts=1)
        if rows:
            self._show_scores(self.sm_scores)
            self.win.status(f"Added to watch: {len(rows)}")
            self.watcher.start()

    # ------------------------------------------------------------ 3. новые токены
    def _tab_new(self) -> QWidget:
        w = QWidget()
        L = QVBoxLayout(w)
        L.setContentsMargins(0, 12, 0, 0)
        L.setSpacing(10)
        L.addWidget(label("Tokens whose pool just appeared. For each: who created it and how many "
                          "tokens they hold, whether the code is verified, the first buyers — and whether your watched "
                          "wallets are among them (★). Flags are facts, not advice: the decision is yours.", "hint", wrap=True))
        r = QHBoxLayout()
        self.nt_chain = chain_combo()
        self.nt_min = QComboBox()
        for v in (10_000, 20_000, 50_000, 100_000):
            self.nt_min.addItem(f"liquidity from ${v:,}".replace(",", " "), v)
        self.nt_min.setCurrentIndex(1)
        r.addWidget(self.nt_chain)
        r.addWidget(self.nt_min)
        r.addWidget(button("Find new tokens", "primary", self._new_tokens))
        r.addStretch(1)
        L.addLayout(r)
        self.nt_info = label("", "faint", wrap=True)
        L.addWidget(self.nt_info)
        self.nt = make_table(["Token", "Pool age", "Liquidity $", "Volume 1 h $", "Buys / sells 1 h",
                              "Price 1 h", "Creator holds", "Code", "Flags"])
        self.nt.itemSelectionChanged.connect(self._nt_detail)
        L.addWidget(with_empty(self.nt, "Click Find new tokens."), 3)
        L.addWidget(label("First buyers of the selected token:", "section"))
        self.nt_b = make_table(["#", "Buyer", "Amount", "Bought (your time)", "Time after launch",
                                "Score"])
        self.nt_b.cellDoubleClicked.connect(lambda r_, _c: self.win.open_wallet(
            self.nt_b.item(r_, 1).text(), self.nt_cur_chain))
        L.addWidget(self.nt_b, 2)
        acts = QHBoxLayout()
        acts.addWidget(button("🧠 Score first buyers", "", lambda: self._nt_buyers_action("score")))
        acts.addWidget(button("🔗 Are first buyers linked", "", lambda: self._nt_buyers_action("links")))
        acts.addWidget(button("Token on GeckoTerminal", "", self._nt_open))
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
        self.nt_info.setText("● Loading new pools and checking each token…")

        def job(progress):
            toks = edge.new_tokens(chain_id, min_res)[:20]
            ex = crypto.Explorer(key, chain_id)
            for i, t in enumerate(toks, 1):
                progress(i, len(toks), f"Checking {t.symbol} ({i}/{len(toks)})…")
                edge.inspect_token(ex, chain_id, t, watched)
            return toks

        def done(toks):
            self.nt_tokens, self.nt_cur_chain = toks, chain_id
            star = sum(1 for t in toks if any(f.startswith("★") for f in t.flags))
            self.nt_info.setText(f"New tokens with liquidity from ${min_res:,}: {len(toks)}".replace(",", " ")
                                 + (f" · with your wallets among first buyers: {star}" if star else "")
                                 + f" · updated {datetime.now():%H:%M:%S}")
            self.nt.setRowCount(len(toks))
            for r, t in enumerate(toks):
                age = (datetime.now(timezone.utc) - t.created).total_seconds() / 3600
                vals = [item(f"{t.symbol} — {t.name}"[:40]), item(f"{age:.1f} h" if age < 48 else f"{age / 24:.0f} days"),
                        item(finder.fmt(t.reserve), True), item(finder.fmt(t.vol1h), True),
                        item(f"{t.buys1h} / {t.sells1h}"), item(f"{t.change1h:+.1f} %" if t.change1h is not None else "—"),
                        item(f"{t.creator_pct:.1f} %" if t.creator_pct is not None else "—"),
                        item({True: "verified", False: "unverified", None: "?"}[t.verified]), item(" · ".join(t.flags))]
                for c, it in enumerate(vals):
                    if any(f.startswith("★") for f in t.flags):
                        it.setForeground(QColor(theme.WARN))
                    self.nt.setItem(r, c, it)
            fit(self.nt, len(toks), 460)
            self.nt.setColumnWidth(8, 520)
            if toks:
                self.nt.selectRow(0)

        self.win.run(job, done, "New tokens",
                     on_fail=lambda m: self.nt_info.setText(f"<span style='color:{theme.BAD}'>{m.splitlines()[0]}</span>"))

    def _nt_selected(self) -> edge.NewToken | None:
        rows = {i.row() for i in self.nt.selectedIndexes()}
        return self.nt_tokens[min(rows)] if rows and self.nt_tokens else None

    def _nt_detail(self):
        t = self._nt_selected()
        if not t:
            return
        watched = {a for (a, c) in self.db.watched() if c == self.nt_cur_chain}
        smart = {r["address"]: LEGACY.get(r["smart"], r["smart"]) for r in self.db.wallets()}
        self.nt_b.setRowCount(len(t.first_buyers))
        for r, (a, v, when) in enumerate(t.first_buyers):
            mins = (when - t.created).total_seconds() / 60
            vals = [item(r + 1, True), item(a, mono=True), item(finder.fmt(v), True),
                    item(when.astimezone().strftime("%d.%m.%Y %H:%M:%S")),
                    item(f"{mins:.0f} min" if mins >= 0 else "before the pool appeared"),
                    item(("★ " if a in watched else "") + (smart.get(a) or ("watched" if a in watched else "")))]
            for c, it in enumerate(vals):
                self.nt_b.setItem(r, c, it)
        self.nt_b.resizeColumnsToContents()

    def _nt_buyers_action(self, what: str):
        t = self._nt_selected()
        if not t or not t.first_buyers:
            QMessageBox.information(self, APP_NAME, "Select a token in the table above.")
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
        L.addWidget(label("One address — I'll find other wallets likely owned by the same person (funded by the same "
                          "private source, or created and funded by it). Several addresses — I'll check whether they're linked "
                          "to each other. A shared exchange source is NOT a link: millions of unrelated people "
                          "are funded through exchanges.", "hint", wrap=True))
        r = QHBoxLayout()
        self.ln_in = QPlainTextEdit()
        self.ln_in.setPlaceholderText("0x… — one address per line")
        self.ln_in.setFixedHeight(90)
        col = QVBoxLayout()
        self.ln_chain = chain_combo()
        col.addWidget(self.ln_chain)
        col.addWidget(button("Find links", "primary", self._links_input))
        col.addStretch(1)
        r.addWidget(self.ln_in, 1)
        r.addLayout(col)
        L.addLayout(r)
        self.ln_info = label("", "botText", wrap=True)
        self.ln_info.setTextFormat(Qt.TextFormat.RichText)
        L.addWidget(self.ln_info)
        self.ln = make_table(["Group", "Wallet", "How linked", "When", "ETH amount"])
        self.ln.cellDoubleClicked.connect(lambda r_, _c: self.win.open_wallet(self.ln.item(r_, 1).text(),
                                                                              self.ln_cur_chain))
        L.addWidget(with_empty(self.ln, "Paste addresses and click Find links. You can also start from other sections: "
                                        "the Links button on buyers and smart wallets."), 1)
        acts = QHBoxLayout()
        acts.addWidget(button("🔔 Watch all found", "", self._links_watch))
        acts.addWidget(button("🧠 Score found", "", lambda: self.score_many(
            [self.ln.item(i, 1).text() for i in range(self.ln.rowCount())], self.ln_cur_chain)))
        acts.addWidget(button("Excel", "", lambda: self.win.export(self.ln, "linked_wallets")))
        acts.addStretch(1)
        L.addLayout(acts)
        L.addWidget(label("A link is a blockchain fact (who funded whom, who sent to whom), not proof of "
                          "a single owner: a family or a company does the same.", "faint", wrap=True))
        self.ln_cur_chain = 1
        return w

    def _links_input(self):
        addrs = [x.strip().lower() for x in self.ln_in.toPlainText().replace(",", " ").split()
                 if x.strip().lower().startswith("0x") and len(x.strip()) == 42]
        if not addrs:
            QMessageBox.information(self, APP_NAME, "Paste at least one address: 0x plus 40 characters.")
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
        self.ln_info.setText("● Checking where the money came from and who sent to whom…")
        if len(addrs) == 1:
            def job(progress):
                ex = crypto.Explorer(key, chain_id)
                return edge.linked_wallets(ex, chain_id, addrs[0], progress)

            def done(res):
                found, notes = res
                self.ln_info.setText(
                    (f"Wallets likely linked to {short(addrs[0])}: <b>{len(found)}</b>." if found else
                     f"No linked wallets found for {short(addrs[0])}.")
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
                txt = (f"Of {len(addrs)} wallets, linked to each other: <b>{in_groups}</b>, groups: <b>{len(cl.groups)}</b>."
                       if cl.groups else f"No links found between the {len(addrs)} wallets — they look like different people.")
                if cl.skipped:
                    txt += ("<br><span style='color:%s'>Shared sources not counted as links: %s</span>"
                            % (theme.MUTED, "; ".join(x[:90] for x in cl.skipped[:4])))
                self.ln_info.setText(txt)
                rows = []
                for gi, g in enumerate(cl.groups, 1):
                    for a in g:
                        reasons = []
                        for ln in cl.links:
                            if a not in (ln.a, ln.b):
                                continue
                            r_ = ln.why if ln.why.startswith("first funds") else (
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

        self.win.run(job, done, "Linked wallets",
                     on_fail=lambda m: self.ln_info.setText(f"<span style='color:{theme.BAD}'>{m.splitlines()[0]}</span>"))

    def _links_watch(self):
        n = 0
        for r in range(self.ln.rowCount()):
            self.db.save_wallet(self.ln.item(r, 1).text(), self.ln_cur_chain, f"link · group {self.ln.item(r, 0).text()}")
            n += 1
        if n:
            self.reload()
            self.watcher.start()
            self.win.status(f"Added to watch: {n}")
