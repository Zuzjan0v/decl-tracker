"""Локальная база SQLite в папке пользователя (%APPDATA%\\DeclTracker)."""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports(
    id INTEGER PRIMARY KEY, filer TEXT NOT NULL, source TEXT, imported_at TEXT);
CREATE TABLE IF NOT EXISTS bond_tx(
    id INTEGER PRIMARY KEY, report_id INTEGER, filer TEXT NOT NULL, row_no TEXT, owner TEXT,
    asset TEXT, issuer TEXT, state TEXT, coupon REAL, maturity TEXT, tx_type TEXT, tx_date TEXT,
    notified TEXT, amount_text TEXT, amount_min INTEGER, amount_max INTEGER,
    UNIQUE(filer, row_no, asset, tx_type, tx_date, amount_text));
CREATE INDEX IF NOT EXISTS ix_bond_filer ON bond_tx(filer);
CREATE INDEX IF NOT EXISTS ix_bond_date ON bond_tx(tx_date);
CREATE TABLE IF NOT EXISTS wallets(
    address TEXT NOT NULL, chain_id INTEGER NOT NULL, label TEXT, note TEXT, added_at TEXT,
    PRIMARY KEY(address, chain_id));
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS signals(
    id INTEGER PRIMARY KEY, time TEXT, address TEXT, chain_id INTEGER, side TEXT, token TEXT, contract TEXT,
    amount REAL, paid TEXT, usd REAL, new_token INTEGER, pool_age_h REAL, hash TEXT, seen INTEGER DEFAULT 0,
    UNIQUE(hash, address, contract, side));
CREATE INDEX IF NOT EXISTS ix_sig_time ON signals(time);
"""
WALLET_EXTRA = {"smart": "TEXT", "score": "TEXT", "last_block": "INTEGER", "alerts": "INTEGER DEFAULT 1"}

BOND_COLS = ["row_no", "owner", "asset", "issuer", "state", "coupon", "maturity", "tx_type",
             "tx_date", "notified", "amount_text", "amount_min", "amount_max"]


def default_path() -> Path:
    base = Path(os.environ.get("APPDATA") or Path.home()) / "DeclTracker"
    base.mkdir(parents=True, exist_ok=True)
    return base / "data.db"


class DB:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else default_path()
        self.con = sqlite3.connect(self.path)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)
        have = {r[1] for r in self.con.execute("PRAGMA table_info(wallets)")}
        for col, typ in WALLET_EXTRA.items():         # старые базы — дописываем новые поля
            if col not in have:
                self.con.execute(f"ALTER TABLE wallets ADD COLUMN {col} {typ}")
        self.con.commit()

    # ---------- настройки ----------
    def get_setting(self, key: str, default: str = "") -> str:
        r = self.con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def set_setting(self, key: str, value: str) -> None:
        self.con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, value))
        self.con.commit()

    # ---------- облигации ----------
    def add_report(self, filer: str, source: str, rows: list[dict]) -> tuple[int, int]:
        """Сохраняет сделки. Возвращает (добавлено, пропущено как дубликаты)."""
        cur = self.con.cursor()
        cur.execute("INSERT INTO reports(filer, source, imported_at) VALUES(?,?,?)",
                    (filer, source, datetime.now().isoformat(timespec="seconds")))
        rid = cur.lastrowid
        added = 0
        for r in rows:
            vals = [r.get(c) for c in BOND_COLS]
            cur.execute(
                f"INSERT OR IGNORE INTO bond_tx(report_id, filer, {', '.join(BOND_COLS)}) "
                f"VALUES(?,?,{','.join('?' * len(BOND_COLS))})", [rid, filer, *vals])
            added += cur.rowcount
        self.con.commit()
        return added, len(rows) - added

    def filers(self) -> list[str]:
        return [r[0] for r in self.con.execute("SELECT DISTINCT filer FROM bond_tx ORDER BY filer")]

    def search_bonds(self, text: str = "", filer: str = "", tx_type: str = "",
                     date_from: str = "", date_to: str = "", state: str = "") -> list[sqlite3.Row]:
        q = "SELECT * FROM bond_tx WHERE 1=1"
        args: list = []
        if text:
            for part in text.split():
                q += " AND (asset LIKE ? OR issuer LIKE ? OR filer LIKE ?)"
                args += [f"%{part}%"] * 3
        if filer:
            q += " AND filer=?"
            args.append(filer)
        if tx_type:
            q += " AND tx_type LIKE ?"
            args.append(f"{tx_type}%")
        if state:
            q += " AND state=?"
            args.append(state)
        if date_from:
            q += " AND tx_date>=?"
            args.append(date_from)
        if date_to:
            q += " AND tx_date<=?"
            args.append(date_to)
        q += " ORDER BY tx_date DESC, filer, CAST(row_no AS INTEGER)"
        return self.con.execute(q, args).fetchall()

    def update_bond(self, tx_id: int, col: str, value) -> None:
        if col not in BOND_COLS + ["filer"]:
            raise ValueError(col)
        self.con.execute(f"UPDATE bond_tx SET {col}=? WHERE id=?", (value, tx_id))
        self.con.commit()

    def delete_bonds(self, ids: list[int]) -> None:
        self.con.executemany("DELETE FROM bond_tx WHERE id=?", [(i,) for i in ids])
        self.con.commit()

    # ---------- кошельки ----------
    def wallets(self) -> list[sqlite3.Row]:
        return self.con.execute("SELECT * FROM wallets ORDER BY added_at DESC").fetchall()

    def save_wallet(self, address: str, chain_id: int, label: str = "", note: str = "") -> None:
        """Добавить или обновить подпись; оценка, слежка и прочие пометки сохраняются."""
        self.con.execute(
            "INSERT INTO wallets(address, chain_id, label, note, added_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(address, chain_id) DO UPDATE SET label=CASE WHEN excluded.label<>'' THEN excluded.label "
            "ELSE wallets.label END, note=CASE WHEN excluded.note<>'' THEN excluded.note ELSE wallets.note END",
            (address.lower(), chain_id, label, note, datetime.now().isoformat(timespec="seconds")))
        self.con.commit()

    def wallet_set(self, address: str, chain_id: int, **fields) -> None:
        for k in fields:
            assert k in WALLET_EXTRA or k in ("label", "note"), k
        sets = ", ".join(f"{k}=?" for k in fields)
        self.con.execute(f"UPDATE wallets SET {sets} WHERE address=? AND chain_id=?",
                         (*fields.values(), address.lower(), chain_id))
        self.con.commit()

    def watched(self) -> dict[tuple[str, int], str]:
        """{(адрес, сеть): подпись} — всё, что в наблюдении."""
        return {(r["address"], r["chain_id"]): (r["label"] or "") for r in self.wallets()}

    # ---------- сигналы слежки ----------
    def add_signal(self, s) -> bool:
        cur = self.con.execute(
            "INSERT OR IGNORE INTO signals(time, address, chain_id, side, token, contract, amount, paid, usd, "
            "new_token, pool_age_h, hash) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (s.time.isoformat(), s.address, s.chain_id, s.side, s.token, s.contract, s.amount, s.paid, s.usd,
             int(s.new_token), s.pool_age_h, s.hash))
        self.con.commit()
        return cur.rowcount > 0

    def signals(self, limit: int = 300) -> list[sqlite3.Row]:
        return self.con.execute("SELECT * FROM signals ORDER BY time DESC LIMIT ?", (limit,)).fetchall()

    def clear_signals(self) -> None:
        self.con.execute("DELETE FROM signals")
        self.con.commit()

    def delete_wallet(self, address: str, chain_id: int) -> None:
        self.con.execute("DELETE FROM wallets WHERE address=? AND chain_id=?", (address.lower(), chain_id))
        self.con.commit()
