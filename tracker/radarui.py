"""Экран «Радар» — начальный: что происходит на рынке прямо сейчас. Любая строка открывает расследование."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QComboBox, QFrame, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from . import btc, crypto, edge, finder, radar, theme
from .app import ago, button, item, label, make_table, page_scroll, short, with_empty

if TYPE_CHECKING:
    from .app import MainWindow

REFRESH_MS = 5 * 60 * 1000


def _tile(title: str):
    f = QFrame()
    f.setObjectName("stat")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(14, 10, 14, 10)
    lay.setSpacing(2)
    lay.addWidget(label(title, "statLabel"))
    v = label("—", "statValue")
    lay.addWidget(v)
    s = label("", "faint", wrap=True)
    lay.addWidget(s)
    return f, v, s


def _panel(title: str, hint: str, body: QWidget) -> QFrame:
    c = QFrame()
    c.setObjectName("card")
    L = QVBoxLayout(c)
    L.setContentsMargins(14, 12, 14, 12)
    L.setSpacing(8)
    top = QHBoxLayout()
    top.addWidget(label(title, "section"))
    top.addStretch(1)
    top.addWidget(label(hint, "faint"))
    L.addLayout(top)
    L.addWidget(body, 1)
    return c


class RadarPage(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.setObjectName("page")
        self.win, self.db = win, win.db
        self.loading: set[str] = set()
        self.trades: list[radar.BigTrade] = []
        self.toks: list = []
        self.sigs: list = []
        inner = QWidget()
        inner.setObjectName("page")
        root = QVBoxLayout(inner)
        root.setContentsMargins(28, 22, 28, 22)
        root.setSpacing(14)

        head = QHBoxLayout()
        tl = QVBoxLayout()
        tl.setSpacing(3)
        tl.addWidget(label("РАДАР · ПРЯМО СЕЙЧАС", "eyebrow"))
        tl.addWidget(label("Что происходит на рынке", "h1"))
        self.info = label("Загружаю…", "sub", wrap=True)
        tl.addWidget(self.info)
        head.addLayout(tl, 1)
        root.addLayout(head)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.chain = QComboBox()
        for cid in crypto.GECKO_NET:
            self.chain.addItem(crypto.chain_by_id(cid).name, cid)
        self.chain.setToolTip("Сеть")
        self.win_min = QComboBox()
        for m, t in ((15, "за 15 минут"), (60, "за час")):
            self.win_min.addItem(t, m)
        self.min_usd = QComboBox()
        for v in (10_000, 50_000, 100_000):
            self.min_usd.addItem(f"сделки от ${v // 1000}k", v)
        for cb in (self.chain, self.win_min, self.min_usd):
            cb.currentIndexChanged.connect(lambda _=0: self.refresh_trades())
            head.addWidget(cb, 0, Qt.AlignmentFlag.AlignBottom)
        head.addWidget(button("Обновить", "", self.refresh, icon="refresh"), 0, Qt.AlignmentFlag.AlignBottom)
        head.addStretch(1)
        root.addLayout(head)

        tiles = QHBoxLayout()
        tiles.setSpacing(10)
        f1, self.v_buy, self.s_buy = _tile("Крупные покупки")
        f2, self.v_sell, self.s_sell = _tile("Крупные продажи")
        f3, self.v_sig, self.s_sig = _tile("Ваши кошельки, 24 ч")
        f4, self.v_btc, self.s_btc = _tile("Крупнейший перевод BTC")
        for f in (f1, f2, f3, f4):
            tiles.addWidget(f, 1)
        root.addLayout(tiles)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.tt = make_table(["Время", "", "Монета", "Количество", "$", "Кошелёк", "Пул"])
        for c, w in enumerate((70, 90, 70, 104, 90, 116)):
            self.tt.setColumnWidth(c, w)
        self.tt.cellDoubleClicked.connect(self._open_trade)
        self.tt.setMinimumHeight(360)
        grid.addWidget(_panel("Крупные сделки на DEX", "двойной щелчок — разобрать сделку по блокчейну",
                              with_empty(self.tt, "Загружаю сделки крупнейших пулов…")), 0, 0, 2, 1)
        self.st = make_table(["Когда", "", "Кошелёк", "Монета", "$"])
        for c, w in enumerate((56, 90, 118, 64)):
            self.st.setColumnWidth(c, w)
        self.st.cellDoubleClicked.connect(self._open_signal)
        grid.addWidget(_panel("Ваши кошельки", "сделки тех, за кем следите", with_empty(
            self.st, "Пока тихо. Откройте любой кошелёк и нажмите «Следить» — его сделки будут появляться здесь.")),
            0, 1)
        self.nt = make_table(["Токен", "Возраст", "Ликвидность $", "За час"])
        for c, w in enumerate((130, 70, 110)):
            self.nt.setColumnWidth(c, w)
        self.nt.cellDoubleClicked.connect(lambda *_: self.win.go_edge(2))
        grid.addWidget(_panel("Новые токены", "пулы с ликвидностью от $20k", with_empty(
            self.nt, "Загружаю новые пулы…")), 1, 1)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        root.addLayout(grid, 1)
        root.addWidget(label("Сделки и новые токены — быстрый обзор по данным GeckoTerminal. Двойной щелчок по сделке "
                             "открывает расследование: программа заново читает транзакцию из блокчейна и показывает "
                             "точную сумму, настоящего покупателя и карту денег.", "faint", wrap=True))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        sc = page_scroll(inner)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lay.addWidget(sc)
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.refresh() if self.isVisible() else None)
        self.timer.start(REFRESH_MS)
        self.started = False

    def showEvent(self, e):
        super().showEvent(e)
        if not self.started:
            self.started = True
            QTimer.singleShot(200, self.refresh)
        self.load_signals()

    # ---------- загрузка
    def refresh(self):
        self.refresh_trades()
        self.refresh_tokens()
        self.refresh_btc()
        self.load_signals()

    def _job(self, name: str, fn, done, title: str, fail):
        if name in self.loading:
            return
        self.loading.add(name)

        def ok(r):
            self.loading.discard(name)
            done(r)

        def bad(m):
            self.loading.discard(name)
            fail(m.splitlines()[0] if m else "")

        self.win.run(fn, ok, title, on_fail=bad)

    def refresh_trades(self):
        cid, mins, usd = self.chain.currentData(), self.win_min.currentData(), self.min_usd.currentData()
        self.info.setText(f"● Читаю сделки крупнейших пулов сети {crypto.chain_by_id(cid).name}…")
        self._job("trades", lambda progress: radar.big_trades(cid, mins, usd, 10, progress), self._trades_done,
                  "Радар", lambda m: self.info.setText(f"<span style='color:{theme.BAD}'>Сделки не загрузились:</span> {m}"))

    def _trades_done(self, r: radar.RadarData):
        self.trades = r.trades
        name = crypto.chain_by_id(r.chain_id).name
        span = "15 минут" if r.minutes == 15 else "час"
        self.info.setText(f"Сеть {name}, сделки от ${int(r.min_usd):,}".replace(",", " ") + f" за последние {span} в {r.pools_checked} "
                          f"самых оборотистых пулах · обновлено {r.when.astimezone():%H:%M:%S} · источник GeckoTerminal")
        nb = sum(1 for t in r.trades if t.side == "buy")
        self.v_buy.setText(f"${finder.fmt(r.buys)}")
        self.v_buy.setStyleSheet(f"color:{theme.GOOD}")
        self.s_buy.setText(f"{nb} сделок · " + ", ".join(self._top(r, "buy")))
        self.v_sell.setText(f"${finder.fmt(r.sells)}")
        self.v_sell.setStyleSheet(f"color:{theme.BAD}")
        self.s_sell.setText(f"{len(r.trades) - nb} сделок · " + ", ".join(self._top(r, "sell")))
        t = self.tt
        t.setRowCount(0)
        t.setRowCount(len(r.trades))
        for i, b in enumerate(r.trades):
            side = item("▲ купил" if b.side == "buy" else "▼ продал")
            side.setForeground(QColor(theme.GOOD if b.side == "buy" else theme.BAD))
            for c, it in enumerate([item(b.time.astimezone().strftime("%H:%M:%S")), side, item(b.token),
                                    item(finder.fmt(b.amount), True), item(finder.fmt(b.usd), True),
                                    item(short(b.wallet), mono=True), item(b.pool)]):
                t.setItem(i, c, it)

    @staticmethod
    def _top(r: radar.RadarData, side: str) -> list[str]:
        by: dict[str, float] = {}
        for t in r.trades:
            if t.side == side:
                by[t.token] = by.get(t.token, 0) + t.usd
        return [k for k, _ in sorted(by.items(), key=lambda x: -x[1])[:3]] or ["нет"]

    def refresh_tokens(self):
        cid = self.chain.currentData()
        self._job("tokens", lambda progress: edge.new_tokens(cid, 20_000, 2)[:10], self._tokens_done, "Новые токены",
                  lambda m: self.nt.setRowCount(0))

    def _tokens_done(self, toks):
        self.toks = toks
        self.nt.setRowCount(len(toks))
        now = datetime.now(timezone.utc)
        for i, x in enumerate(toks):
            age = (now - x.created).total_seconds() / 3600
            ch = item(f"{x.change1h:+.1f} %" if x.change1h is not None else "—", True)
            if x.change1h is not None:
                ch.setForeground(QColor(theme.GOOD if x.change1h >= 0 else theme.BAD))
            for c, it in enumerate([item(x.symbol), item(f"{age:.1f} ч" if age < 48 else f"{age / 24:.0f} дн"),
                                    item(finder.fmt(x.reserve), True), ch]):
                self.nt.setItem(i, c, it)

    def refresh_btc(self):
        now = datetime.now(timezone.utc)
        self.s_btc.setText("читаю последние блоки…")
        self._job("btc", lambda progress: btc.btc_whales(now - timedelta(minutes=20), 20, progress, top=5,
                                                         per_block=10, max_blocks=3),
                  self._btc_done, "Bitcoin", lambda m: self.s_btc.setText("mempool.space не ответил"))

    def _btc_done(self, r):
        if not r.moves:
            self.v_btc.setText("—")
            self.s_btc.setText("за 40 минут новых блоков не было" if not r.blocks else "крупных переводов нет")
            return
        m = r.moves[0]
        self.v_btc.setText(f"{finder.fmt(m.moved)} BTC")
        self.s_btc.setText((f"≈ ${finder.fmt(m.usd)} · " if m.usd else "") + f"{m.kind.lower()} · блок {m.height}, "
                           f"{ago(m.time)}")

    def load_signals(self):
        since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        rows = [r for r in self.db.signals(40) if (r["time"] or "") >= since[:19]]
        self.sigs = rows[:12]
        self.v_sig.setText(str(len(rows)))
        self.s_sig.setText(f"под наблюдением: {len(self.db.watched())}")
        self.st.setRowCount(len(self.sigs))
        for i, r in enumerate(self.sigs):
            try:
                t = datetime.fromisoformat(r["time"])
                t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
                when = t.astimezone().strftime("%H:%M")
            except (TypeError, ValueError):
                when = ""
            side = item("▲ купил" if r["side"] == "buy" else "▼ продал")
            side.setForeground(QColor(theme.GOOD if r["side"] == "buy" else theme.BAD))
            for c, it in enumerate([item(when), side, item(short(r["address"]), mono=True), item(r["token"]),
                                    item(finder.fmt(r["usd"]) if r["usd"] else "", True)]):
                self.st.setItem(i, c, it)

    # ---------- переходы в расследование
    def _open_trade(self, r: int, c: int):
        if not 0 <= r < len(self.trades):
            return
        b = self.trades[r]
        if c == 5:
            self.win.investigate_wallet(b.wallet, b.chain_id)
        else:
            self.win.investigate(b.tx)

    def _open_signal(self, r: int, _c: int):
        if 0 <= r < len(self.sigs):
            s = self.sigs[r]
            self.win.investigate_wallet(s["address"], s["chain_id"])
