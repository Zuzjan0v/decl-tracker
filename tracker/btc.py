"""Настоящая сеть Bitcoin через mempool.space (открытый API, без ключа).

Что видно: крупные переводы BTC между адресами в каждом блоке. Чего не видно: сами покупки и продажи на биржах —
они происходят внутри биржи и в блокчейн не попадают. Поэтому здесь «крупнейшие переводы», а не «продажи».
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import crypto

API = "https://mempool.space/api"
_last = [0.0]


def _get(path: str, raw: bool = False):
    w = 0.35 - (time.monotonic() - _last[0])
    if w > 0:
        time.sleep(w)
    _last[0] = time.monotonic()
    if not raw:
        return crypto.http_json(API + path, what="mempool.space")
    import urllib.error
    import urllib.request
    for attempt in range(4):
        try:
            req = urllib.request.Request(API + path, headers=crypto.UA)
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt == 3:
                raise crypto.ApiError(f"Can't reach mempool.space: {e}") from e
            time.sleep(2.0 * (attempt + 1))


# ---------------------------------------------------------------- разбор блока целиком (один запрос на блок)
def _varint(b: bytes, i: int) -> tuple[int, int]:
    x = b[i]
    if x < 0xfd:
        return x, i + 1
    n = {0xfd: 2, 0xfe: 4, 0xff: 8}[x]
    return int.from_bytes(b[i + 1:i + 1 + n], "little"), i + 1 + n


def parse_block(b: bytes) -> list[tuple[str, int, int, int]]:
    """[(txid, сумма выходов в сатоши, входов, выходов)] — без coinbase."""
    out = []
    n, i = _varint(b, 80)
    for k in range(n):
        start = i
        i += 4
        segwit = b[i] == 0 and b[i + 1] == 1
        if segwit:
            i += 2
        body_from = i
        nin, i = _varint(b, i)
        for _ in range(nin):
            i += 36
            ln, i = _varint(b, i)
            i += ln + 4
        nout, i = _varint(b, i)
        total = 0
        for _ in range(nout):
            total += int.from_bytes(b[i:i + 8], "little")
            i += 8
            ln, i = _varint(b, i)
            i += ln
        body_to = i
        if segwit:
            for _ in range(nin):
                items, i = _varint(b, i)
                for _ in range(items):
                    ln, i = _varint(b, i)
                    i += ln
        lock = b[i:i + 4]
        i += 4
        legacy = b[start:start + 4] + b[body_from:body_to] + lock
        txid = hashlib.sha256(hashlib.sha256(legacy).digest()).digest()[::-1].hex()
        if k > 0:
            out.append((txid, total, nin, nout))
    return out


@dataclass
class BtcMove:
    txid: str
    time: datetime
    height: int
    moved: float                    # BTC, ушедшие на адреса, которых нет среди отправителей (без сдачи)
    usd: float | None
    senders: list[str]
    receivers: list[tuple[str, float]]  # крупнейшие получатели (адрес, BTC)
    n_in: int
    n_out: int
    fee: float
    kind: str


@dataclass
class BtcResult:
    when_utc: datetime
    window_min: int
    blocks: list[tuple[int, datetime, int]] = field(default_factory=list)   # (высота, время, транзакций)
    moves: list[BtcMove] = field(default_factory=list)
    checked: int = 0
    skipped_blocks: int = 0
    price: float | None = None


def _blocks_between(a: datetime, b: datetime) -> list[dict]:
    """Блоки, время которых попадает в [a, b]. Время блока ставит майнер — точность ± пара минут."""
    tip = int(_get("/blocks/tip/height"))
    end_ts = int(b.timestamp())
    try:
        h = int(_get(f"/v1/mining/blocks/timestamp/{end_ts}")["height"])
    except (crypto.ApiError, KeyError, TypeError, ValueError):
        h = tip
    h = min(tip, h + 3)               # время блоков не строго растёт — берём с запасом
    found: dict[int, dict] = {}
    while h > 0:
        page = _get(f"/v1/blocks/{h}")
        if not page:
            break
        for blk in page:
            t = datetime.fromtimestamp(int(blk["timestamp"]), tz=timezone.utc)
            if a <= t <= b:
                found[int(blk["height"])] = blk
        if datetime.fromtimestamp(int(page[-1]["timestamp"]), tz=timezone.utc) < a - timedelta(minutes=30):
            break
        h = int(page[-1]["height"]) - 1
    return [found[k] for k in sorted(found)]


def _kind(n_in: int, n_out: int, moved: float, total_out: float) -> str:
    if n_out >= 20:
        return "Mass payout (looks like an exchange or pool withdrawal)"
    if n_in >= 20 and n_out <= 2:
        return "Consolidation into one address"
    if total_out and moved / total_out < 0.05:
        return "Shuffle between own addresses"
    return "Transfer"


def btc_whales(when_utc: datetime, window_min: int, progress=lambda *a: None, top: int = 15,
               per_block: int = 25, max_blocks: int = 8) -> BtcResult:
    a, b = when_utc - timedelta(minutes=window_min), when_utc + timedelta(minutes=window_min)
    res = BtcResult(when_utc, window_min)
    progress(0, 0, "Bitcoin: finding blocks for this time (mempool.space)…")
    blocks = _blocks_between(a, b)
    res.skipped_blocks = max(0, len(blocks) - max_blocks)
    blocks = blocks[-max_blocks:]
    moves: list[BtcMove] = []
    for bi, blk in enumerate(blocks, 1):
        hgt = int(blk["height"])
        bt = datetime.fromtimestamp(int(blk["timestamp"]), tz=timezone.utc)
        progress(bi, len(blocks), f"Bitcoin: reading block {hgt} ({bi} of {len(blocks)})…")
        txs = parse_block(_get(f"/block/{blk['id']}/raw", raw=True))
        if len(txs) + 1 != int(blk.get("tx_count") or len(txs) + 1):
            raise crypto.ApiError(f"Block {hgt} wasn't fully parsed — not showing its data")
        res.blocks.append((hgt, bt, len(txs) + 1))
        for j, (txid, _tot, _ni, _no) in enumerate(sorted(txs, key=lambda x: -x[1])[:per_block], 1):
            progress(bi, len(blocks), f"Bitcoin: block {hgt}, large transaction {j} of {per_block}…")
            tx = _get(f"/tx/{txid}")
            ins = {(v.get("prevout") or {}).get("scriptpubkey_address") for v in tx.get("vin", [])} - {None}
            outs = [(o.get("scriptpubkey_address") or "(no address)", int(o.get("value") or 0) / 1e8)
                    for o in tx.get("vout", [])]
            moved = sum(v for ad, v in outs if ad not in ins)
            total_out = sum(v for _, v in outs)
            res.checked += 1
            rec = sorted([(ad, v) for ad, v in outs if ad not in ins], key=lambda x: -x[1])
            moves.append(BtcMove(txid, bt, hgt, moved, None, sorted(ins)[:3], rec[:3], len(tx.get("vin", [])),
                                 len(outs), int(tx.get("fee") or 0) / 1e8,
                                 _kind(len(tx.get("vin", [])), len(outs), moved, total_out)))
    try:                                                  # цена BTC — Binance, минутные свечи
        c = crypto.klines("BTCUSDT", when_utc - timedelta(minutes=2), min(datetime.now(timezone.utc), when_utc + timedelta(minutes=2)), "1m")
        res.price = c[len(c) // 2].close if c else None
    except crypto.ApiError:
        res.price = None
    for m in moves:
        m.usd = m.moved * res.price if res.price else None
    res.moves = sorted(moves, key=lambda m: -m.moved)[:top]
    return res
