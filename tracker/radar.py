"""Радар: что происходит на рынке прямо сейчас — крупные сделки на DEX, крупные переводы BTC, новые токены.

Крупные сделки — из GeckoTerminal (сделки самых оборотистых пулов). Это быстрый обзор: у каждой строки есть хеш,
и по щелчку программа разбирает сделку заново по самому блокчейну, с точной суммой и настоящим покупателем.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import crypto

QUIET = crypto.STABLES | {"USDC.E", "USDT0", "USDS", "CRVUSD", "USD1", "GHO", "FRAX", "RLUSD", "SUSDE", "SDAI"}


@dataclass
class BigTrade:
    time: datetime
    chain_id: int
    side: str            # buy / sell — с точки зрения монеты token
    token: str
    token_addr: str
    amount: float
    usd: float
    wallet: str          # кто подписал транзакцию
    tx: str
    pool: str


@dataclass
class RadarData:
    chain_id: int
    minutes: int
    min_usd: float
    trades: list
    pools_checked: int
    when: datetime

    @property
    def buys(self) -> float:
        return sum(t.usd for t in self.trades if t.side == "buy")

    @property
    def sells(self) -> float:
        return sum(t.usd for t in self.trades if t.side == "sell")


def big_trades(chain_id: int, minutes: int = 15, min_usd: float = 10_000, pools: int = 12,
               progress=lambda *a: None) -> RadarData:
    net = crypto.GECKO_NET.get(chain_id)
    now = datetime.now(timezone.utc)
    if not net:
        return RadarData(chain_id, minutes, min_usd, [], 0, now)
    progress(0, 0, "Радар: самые оборотистые пулы…")
    d = crypto._gecko(f"/networks/{net}/pools?page=1&sort=h24_volume_usd_desc&include=base_token,quote_token")
    toks = {x["id"]: x["attributes"] for x in d.get("included", [])}
    since = now - timedelta(minutes=minutes)
    out: dict[tuple, BigTrade] = {}
    checked = 0
    for pool in d.get("data", []):
        if checked >= pools:
            break
        rel = pool.get("relationships", {})
        base = toks.get(rel.get("base_token", {}).get("data", {}).get("id"), {})
        quote = toks.get(rel.get("quote_token", {}).get("data", {}).get("id"), {})
        bs, qs = (base.get("symbol") or "").upper(), (quote.get("symbol") or "").upper()
        if not base or not quote or (bs in QUIET and qs in QUIET):
            continue                                   # обмен стейблкоина на стейблкоин — не «покупка»
        subj = quote if bs in QUIET else base          # монета, о которой сделка (не доллар)
        sa = (subj.get("address") or "").lower()
        checked += 1
        progress(checked, pools, f"Радар: сделки пула {pool['attributes'].get('name', '')} ({checked} из {pools})…")
        try:
            tr = crypto._gecko(f"/networks/{net}/pools/{pool['attributes']['address']}/trades"
                               f"?trade_volume_in_usd_greater_than={int(min_usd)}")
        except (crypto.ApiError, OSError, ValueError):
            continue
        for x in tr.get("data", []):
            a = x.get("attributes", {})
            if a.get("is_anomalous"):
                continue
            try:
                t = datetime.fromisoformat(a["block_timestamp"].replace("Z", "+00:00"))
                usd = float(a.get("volume_in_usd") or 0)
            except (KeyError, ValueError):
                continue
            if t < since or usd < min_usd:
                continue
            got = (a.get("to_token_address") or "").lower() == sa
            amt = float(a.get("to_token_amount") if got else a.get("from_token_amount") or 0)
            k = (a.get("tx_hash"), sa)
            if k in out:
                continue
            out[k] = BigTrade(t, chain_id, "buy" if got else "sell", subj.get("symbol") or "?", sa, amt, usd,
                              (a.get("tx_from_address") or "").lower(), a.get("tx_hash") or "",
                              pool["attributes"].get("name", ""))
    trades = sorted(out.values(), key=lambda b: -b.usd)
    return RadarData(chain_id, minutes, min_usd, trades, checked, now)
