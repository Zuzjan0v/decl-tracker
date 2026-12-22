"""Преимущество на открытых данных: «умные» кошельки, связанные кошельки, новые токены, разбор сделок для слежки.

Всё считается только из блокчейна (Etherscan) и цен DEX (GeckoTerminal). Ничего не угадываем: каждая оценка
сопровождается цифрами, из которых она получена.
"""
from __future__ import annotations

import statistics
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import crypto, finder, owner

ZERO = "0x" + "0" * 40
HIT = 0.10            # «попадание» — рост цены ≥ 10 % за сутки после покупки
HORIZON = timedelta(hours=24)

# чем платят — такие токены не считаем «покупкой идеи»
BASE_SYMBOLS = {"WETH", "ETH", "USDT", "USDC", "DAI", "WBTC", "USDE", "USDS", "PYUSD", "CRVUSD", "FDUSD", "USD1",
                "STETH", "WSTETH", "CBBTC", "FRAX", "GHO", "TUSD", "BUSD", "WBNB", "WPOL", "WMATIC", "USDC.E"}


def base_contracts(chain_id: int) -> set[str]:
    return {a.lower() for a in crypto.TOKENS.get(chain_id, {}).values()
            if a.lower() not in _NOT_BASE}


_NOT_BASE = {"0x514910771af9ca656af840dff83e8264ecf986ca", "0x1f9840a85d5af5bf1d1762f925bdaddc4201f984",
             "0x6982508145454ce325ddbe47a25d4ec3d2311933", "0x95ad61b0a150d79219dcf64e1e6cc01f0b64c4ce",
             "0x912ce59144191c1204e64559fe8253a0e49e6548"}   # LINK, UNI, PEPE, SHIB, ARB — это «идеи», а не валюта


def is_base(t: crypto.Transfer, chain_id: int) -> bool:
    return t.contract.lower() in base_contracts(chain_id) or t.token.upper() in BASE_SYMBOLS


# ---------------------------------------------------------------- разбор сделок кошелька

@dataclass
class Trade:
    time: datetime
    hash: str
    side: str            # «buy» / «sell» / «send» / «receive»
    token: str
    contract: str
    amount: float
    paid: str = ""       # чем заплатил / что получил взамен («1 200 USDT», «ETH»)
    counterparty: str = ""
    pay: list = field(default_factory=list)   # [(символ, контракт, количество)] — точная оплата для цены входа
    decimals: int = 18


def trades_of(ex: crypto.Explorer, chain_id: int, address: str, transfers: list[crypto.Transfer],
              signer_cache: dict | None = None) -> list[Trade]:
    """Сделки кошелька по его переводам: покупка = получил токен и в той же транзакции отдал другой токен или
    сам подписал транзакцию (обмен за ETH). Токены, присланные без его участия (раздачи, спам), — не покупки."""
    a = address.lower()
    signer_cache = {} if signer_cache is None else signer_cache
    sent, back, covered = _prefetch(ex, a, transfers)
    by_tx: dict[str, list[crypto.Transfer]] = {}
    for t in transfers:
        by_tx.setdefault(t.hash, []).append(t)
    out: list[Trade] = []
    for h, ts in by_tx.items():
        net: dict[str, float] = {}
        meta: dict[str, crypto.Transfer] = {}
        for t in ts:
            c = t.contract.lower()
            meta[c] = t
            if t.receiver.lower() == a:
                net[c] = net.get(c, 0.0) + t.amount
            if t.sender.lower() == a:
                net[c] = net.get(c, 0.0) - t.amount
        gave = {c: -v for c, v in net.items() if v < 0}
        got = {c: v for c, v in net.items() if v > 0}
        if not gave and not got:
            continue

        blk = ts[0].block

        def info() -> tuple[str, float]:
            """(кто подписал, сколько ETH он приложил к транзакции)."""
            if blk >= covered:                       # история кошелька загружена: не в списке — значит, подписал не он
                return (a, sent[h]) if h in sent else ("", 0.0)
            if h not in signer_cache:
                try:
                    tx = ex.tx(h)
                    signer_cache[h] = ((tx.get("from") or "").lower(), int(tx.get("value") or "0x0", 16) / 1e18)
                except (crypto.ApiError, ValueError):
                    signer_cache[h] = ("", 0.0)
            return signer_cache[h]

        def eth_back() -> float:
            """Сколько ETH вернулось кошельку внутри транзакции (продажа токена за ETH)."""
            if blk >= covered:
                return back.get(h, 0.0)
            try:
                rows = ex._get(module="account", action="txlistinternal", txhash=h)
            except crypto.ApiError:
                return 0.0
            return sum(int(r.get("value") or 0) / 1e18 for r in (rows if isinstance(rows, list) else []) if isinstance(r, dict)
                       and (r.get("to") or "").lower() == a and r.get("isError", "0") == "0")

        when = ts[0].time
        for c, v in got.items():
            t = meta[c]
            if is_base(t, chain_id):
                continue
            if gave:
                paid = ", ".join(f"{finder.fmt(x)} {meta[k].token}" for k, x in gave.items())
                out.append(Trade(when, h, "buy", t.token, c, v, paid,
                                 pay=[(meta[k].token, k, x) for k, x in gave.items()] if len(got) == 1 else [],
                                 decimals=t.decimals))
                continue
            signer, eth = info()
            if signer == a and eth > 0:            # обмен ETH → токен: ETH приложен к транзакции
                out.append(Trade(when, h, "buy", t.token, c, v, f"{finder.fmt(eth)} ETH",
                                 pay=[("ETH", "", eth)] if len(got) == 1 else [], decimals=t.decimals))
            else:                                   # бесплатное получение: раздача, награда, перевод
                out.append(Trade(when, h, "receive", t.token, c, v, "", t.sender.lower()))
        for c, v in gave.items():
            t = meta[c]
            if is_base(t, chain_id):
                continue
            if got:
                got_txt = ", ".join(f"{finder.fmt(x)} {meta[k].token}" for k, x in got.items())
                out.append(Trade(when, h, "sell", t.token, c, v, got_txt,
                                 pay=[(meta[k].token, k, x) for k, x in got.items()] if len(gave) == 1 else [],
                                 decimals=t.decimals))
                continue
            back_eth = eth_back() if info()[0] == a else 0.0
            if back_eth > 0:                        # продажа токена за ETH (ETH пришёл внутренним переводом)
                out.append(Trade(when, h, "sell", t.token, c, v, f"{finder.fmt(back_eth)} ETH",
                                 pay=[("ETH", "", back_eth)] if len(gave) == 1 else [], decimals=t.decimals))
            else:
                rcv = next((x.receiver.lower() for x in ts if x.contract.lower() == c and x.sender.lower() == a), "")
                out.append(Trade(when, h, "send", t.token, c, v, "", rcv))
    out.sort(key=lambda x: x.time, reverse=True)
    return out


def _prefetch(ex: crypto.Explorer, a: str, transfers: list[crypto.Transfer], pages: int = 10):
    """Одним махом: транзакции, которые кошелёк подписал сам (с суммой ETH), и ETH, пришедший ему внутренними
    переводами. Возвращает (hash→ETH отправлено, hash→ETH получено, с какого блока данные полные)."""
    if not transfers:
        return {}, {}, 1 << 62
    lo = min(t.block for t in transfers)
    sent: dict[str, float] = {}
    back: dict[str, float] = {}
    covered = lo
    for action, store in (("txlist", sent), ("txlistinternal", back)):
        oldest = None
        full = False
        for page in range(1, pages + 1):
            try:
                rows = ex._get(module="account", action=action, address=a, startblock=lo, endblock=99999999,
                               page=page, offset=1000, sort="desc")
            except crypto.ApiError:
                rows = []
                break
            if not isinstance(rows, list):
                break
            for r in rows:
                if not isinstance(r, dict) or r.get("isError", "0") != "0":
                    continue
                h = r.get("hash") or ""
                v = int(r.get("value") or 0) / 1e18
                if action == "txlist" and (r.get("from") or "").lower() == a:
                    store[h] = v
                elif action == "txlistinternal" and (r.get("to") or "").lower() == a:
                    store[h] = store.get(h, 0.0) + v
                oldest = int(r["blockNumber"]) if oldest is None else min(oldest, int(r["blockNumber"]))
            if len(rows) < 1000:
                full = True
                break
        if not full and oldest is not None:       # не всё влезло — старее этого блока проверяем по одной
            covered = max(covered, oldest + 1)
    return sent, back, covered


# ---------------------------------------------------------------- цены по часам (с кэшем)

_HOURLY: dict[tuple[int, str], list[crypto.Candle]] = {}
_POOL: dict[tuple[int, str], tuple[str, float, datetime | None]] = {}


def top_pool(chain_id: int, token: str) -> tuple[str, float, datetime | None]:
    """(адрес главного пула, ликвидность $, когда создан пул) — по GeckoTerminal."""
    k = (chain_id, token.lower())
    if k not in _POOL:
        net = crypto.GECKO_NET.get(chain_id)
        res = ("", 0.0, None)
        if net:
            try:
                d = crypto._gecko(f"/networks/{net}/tokens/{token.lower()}/pools?page=1").get("data") or []
            except (crypto.ApiError, OSError, ValueError):
                d = []
            if d:
                # цену берём там, где больше всего торгуют (там свечи без пропусков); возраст — по самому первому пулу
                best = max(d, key=lambda p: (float((p["attributes"].get("volume_usd") or {}).get("h24") or 0),
                                             float(p["attributes"].get("reserve_in_usd") or 0)))
                at = best["attributes"]
                made = [datetime.fromisoformat(p["attributes"]["pool_created_at"].replace("Z", "+00:00"))
                        for p in d if p["attributes"].get("pool_created_at")]
                res = (at["address"], float(at.get("reserve_in_usd") or 0), min(made) if made else None)
        _POOL[k] = res
    return _POOL[k]


def hourly(chain_id: int, token: str, since: datetime) -> list[crypto.Candle]:
    """Часовые свечи токена от `since` до сейчас (по 1000 свечей за запрос ≈ 41 день)."""
    k = (chain_id, token.lower())
    have = _HOURLY.get(k, [])
    if have and have[0].time <= since:
        return have
    pool, _, _ = top_pool(chain_id, token)
    if not pool:
        return []
    net = crypto.GECKO_NET[chain_id]
    before = int((have[0].time if have else datetime.now(timezone.utc) + timedelta(hours=1)).timestamp())
    rows_all = list(have)
    for _ in range(6):
        q = urllib.parse.urlencode({"aggregate": 1, "before_timestamp": before, "limit": 1000, "currency": "usd",
                                    "token": token.lower()})
        try:
            rows = crypto._gecko(f"/networks/{net}/pools/{pool}/ohlcv/hour?{q}")["data"]["attributes"]["ohlcv_list"]
        except (crypto.ApiError, OSError, ValueError, KeyError):
            break
        if not rows:
            break
        rows_all += [crypto.Candle(datetime.fromtimestamp(r[0], tz=timezone.utc), float(r[1]), float(r[2]),
                                   float(r[3]), float(r[4]), float(r[5])) for r in rows]
        oldest = min(r[0] for r in rows)
        if oldest <= since.timestamp() or len(rows) < 1000:
            break
        before = oldest
    uniq = {c.time: c for c in rows_all}
    _HOURLY[k] = sorted(uniq.values(), key=lambda c: c.time)
    return _HOURLY[k]


# ---------------------------------------------------------------- «умный» ли кошелёк

_ETH_USD: dict[int, float] = {}
LIQUID_USD = 50_000      # свечам DEX верим только для токенов, где в пулах от $50 тыс.

# валюты, в которых считаем цену сделки: контракт → (символ, знаков после запятой)
QUOTE = {
    1: {"0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2": ("WETH", 18), "0xdac17f958d2ee523a2206206994597c13d831ec7": ("USDT", 6),
        "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": ("USDC", 6), "0x6b175474e89094c44da98b954eedeac495271d0f": ("DAI", 18)},
    42161: {"0x82af49447d8a07e3bd95bd0d56f35241523fbab1": ("WETH", 18), "0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9": ("USDT", 6),
            "0xaf88d065e77c8cc2239327c5edb3a432268e5831": ("USDC", 6)},
    137: {"0x7ceb23fd6bc0add59e62ac25578270cff1b9f619": ("WETH", 18), "0xc2132d05d31c914a87c6611c10748aeb04b58e8f": ("USDT", 6),
          "0x3c499c542cef5e3811e1192ce70d8cc03d5c3359": ("USDC", 6)},
}


def swap_price(ex: crypto.Explorer, chain_id: int, token: str, decimals: int, when: datetime,
               window: timedelta = timedelta(hours=3), n: int = 7) -> tuple[float | None, int]:
    """Цена токена по НАСТОЯЩИМ сделкам рядом с моментом `when`: в каждой сделке — сколько WETH/USDT/USDC/DAI
    отдали или получили за токен (из записей транзакции). Медиана ближайших сделок. (цена $, сколько сделок)."""
    token = token.lower()
    try:
        s_ = ex.block_by_time(int((when - window).timestamp()), "after")
        e_ = ex.block_by_time(int(min(when + window, datetime.now(timezone.utc)).timestamp()), "before")
        rows, _ = ex.token_transfers(contract=token, start=s_, end=e_, max_rows=1000)
    except crypto.ApiError:
        return None, 0
    by: dict[str, datetime] = {}
    for r in rows:
        by.setdefault(r.hash, r.time)
    quotes = QUOTE.get(chain_id, {})
    prices: list[float] = []
    for h, t in sorted(by.items(), key=lambda kv: abs((kv[1] - when).total_seconds()))[:n * 2]:
        try:
            logs = (ex.receipt(h) or {}).get("logs") or []
        except crypto.ApiError:
            continue
        tok_amt, q_usd = 0.0, 0.0
        for lg in logs:
            tp = lg.get("topics") or []
            if len(tp) != 3 or tp[0].lower() != crypto.TRANSFER_TOPIC or lg.get("data") in (None, "0x"):
                continue
            c = (lg.get("address") or "").lower()
            v = int(lg["data"], 16)
            if c == token:
                tok_amt = max(tok_amt, v / 10 ** decimals)
            elif c in quotes:
                sym, dec = quotes[c]
                x = v / 10 ** dec
                if sym == "WETH":
                    p = eth_usd(t)
                    x = x * p if p else 0.0
                q_usd = max(q_usd, x)
        if tok_amt > 0 and q_usd > 0:
            prices.append(q_usd / tok_amt)
        if len(prices) >= n:
            break
    return (statistics.median(prices), len(prices)) if prices else (None, 0)


def eth_usd(when: datetime) -> float | None:
    k = int(when.timestamp() // 60)
    if k not in _ETH_USD:
        try:
            cs = crypto.klines("ETHUSDT", when - timedelta(minutes=1), when + timedelta(minutes=1))
            _ETH_USD[k] = cs[0].close if cs else None
        except crypto.ApiError:
            _ETH_USD[k] = None
    return _ETH_USD[k]


def entry_price(t: Trade) -> float | None:
    """Точная цена покупки в $: сколько он заплатил (ETH, WETH или стейблкоин) / сколько получил."""
    if not t.pay or not t.amount:
        return None
    usd = 0.0
    for sym, _c, x in t.pay:
        u = sym.upper()
        if u in ("ETH", "WETH"):
            p = eth_usd(t.time)
            if not p:
                return None
            usd += x * p
        elif u in crypto.STABLES:
            usd += x
        else:
            return None
    return usd / t.amount if usd > 0 else None


@dataclass
class BuyResult:
    trade: Trade
    price_buy: float | None = None
    price_24h: float | None = None
    peak_24h: float | None = None
    price_now: float | None = None
    note: str = ""

    @property
    def ret24(self) -> float | None:
        return self.price_24h / self.price_buy - 1 if self.price_buy and self.price_24h else None

    @property
    def peak(self) -> float | None:
        return self.peak_24h / self.price_buy - 1 if self.price_buy and self.peak_24h else None


@dataclass
class Score:
    address: str
    chain_id: int
    buys: list[BuyResult] = field(default_factory=list)
    judged: int = 0
    hits: int = 0
    median: float | None = None
    verdict: str = ""        # «Умный», «Средне», «Чаще в минус», «Мало данных»
    text: str = ""

    @property
    def smart(self) -> bool:
        return self.verdict == "Smart"


def score_wallet(ex: crypto.Explorer, chain_id: int, address: str, progress=lambda *a: None,
                 max_buys: int = 12, transfers: list[crypto.Transfer] | None = None) -> Score:
    """Оценка по фактам: что было с ценой через 24 ч после каждой его покупки (последние покупки разных токенов)."""
    a = address.lower()
    sc = Score(a, chain_id)
    if transfers is None:
        progress(0, 0, f"Loading trades of {a[:10]}…")
        transfers, _ = ex.token_transfers(address=a, sort="desc", max_rows=3000)
    now = datetime.now(timezone.utc)
    trades = [t for t in trades_of(ex, chain_id, a, transfers) if t.side == "buy"]
    seen, picked = set(), []
    first_buy: dict[str, Trade] = {}       # самая ранняя покупка каждого токена — момент входа
    for t in sorted(trades, key=lambda x: x.time):
        first_buy.setdefault(t.contract, t)
    ordered = sorted(first_buy.values(), key=lambda x: x.time, reverse=True)
    fresh = [t for t in ordered if t.time > now - HORIZON][:3]          # ещё рано судить — просто покажем
    for t in [t for t in ordered if t.time <= now - HORIZON]:
        if t.contract in seen:
            continue
        seen.add(t.contract)
        picked.append(t)
        if len(picked) >= max_buys:
            break
    picked = fresh + picked
    for i, t in enumerate(picked, 1):
        progress(i, len(picked), f"Checking the price of {t.token} after the buy ({i}/{len(picked)})…")
        br = BuyResult(t)
        entry = entry_price(t)
        _pool, reserve, _ = top_pool(chain_id, t.contract)
        liquid = reserve >= LIQUID_USD
        cs = hourly(chain_id, t.contract, t.time - timedelta(hours=2)) if liquid or not entry else []
        if not entry and (not cs or cs[0].time > t.time):
            br.note = "no price history (too long ago or no DEX pool)"
            sc.buys.append(br)
            continue
        at = [c for c in cs if c.time <= t.time]
        br.price_buy = entry or (at[-1].close if at else None)
        if entry:
            br.note = "entry price — from the amount actually paid"
        end = t.time + HORIZON
        after = [c for c in cs if t.time < c.time <= end]
        br.price_now = cs[-1].close if cs and liquid else None
        near_buy = entry or (at and (t.time - at[-1].time) <= timedelta(hours=3))
        near_end = [c for c in cs if abs((c.time - end).total_seconds()) <= 3 * 3600]
        if end <= now and not near_buy:
            br.price_buy = None
            br.note = "no DEX trades at the time of the buy — price unknown, not scored"
        elif end <= now:
            # цена через сутки — по настоящим сделкам; свечи — только для ликвидных токенов
            p24, k = swap_price(ex, chain_id, t.contract, t.decimals, end)
            if p24:
                br.price_24h = p24
                br.note = (br.note + "; " if br.note else "") + f"price 24 h later — median of {k} real trades"
            elif liquid and near_end:
                br.price_24h = statistics.median(c.close for c in near_end)
            else:
                br.note = "no trades 24 h later with a clear price — not scored"
            if liquid and after:
                br.peak_24h = max([c.close for c in after] + [br.price_buy, br.price_24h or 0])
        elif end > now:
            br.note = "less than 24 h ago"
        sc.buys.append(br)
    rets = [b.ret24 for b in sc.buys if b.ret24 is not None]
    # через сутки сделок нет — токен, скорее всего, «умер». Не выкидываем (иначе любой кошелёк выглядит умнее),
    # а честно считаем неудачей.
    dead = sum(1 for b in sc.buys if b.note.startswith("no trades 24 h later"))
    sc.judged = len(rets) + dead
    sc.hits = sum(1 for r in rets if r >= HIT)
    sc.median = statistics.median(rets) if rets else None          # только по сделкам с известной ценой
    pays = [b.trade.paid for b in sc.buys if b.trade.paid]
    same = max((pays.count(x) for x in set(pays)), default=0)
    bot_note = (f" Buys with the same amount ({max(set(pays), key=pays.count)}) almost every new token — "
                "looks like a sniper bot." if same >= 5 and same >= len(pays) * 0.6 else "")
    if sc.judged < 4:
        sc.verdict = "Not enough data"
        sc.text = f"Trades with a known outcome: {sc.judged} — at least 4 are needed for a verdict." + bot_note
    else:
        rate = sc.hits / sc.judged
        if rate >= 0.6 and (sc.median or 0) >= 0.05 and dead <= sc.judged * 0.25:
            sc.verdict = "Smart"
        elif rate <= 0.3 and (sc.median or 0) < 0:
            sc.verdict = "Mostly losing"
        else:
            sc.verdict = "Average"
        sc.text = (f"{sc.hits} of {sc.judged} buys rose 10%+ within 24 h"
                   + (f" (including {dead} tokens that stopped trading within 24 h — counted as losses)" if dead else "")
                   + (f"; median where the price is known: {sc.median * 100:+.1f} %." if sc.median is not None else ".")
                   + bot_note)
    return sc


# ---------------------------------------------------------------- поиск умных кошельков по токену

@dataclass
class Discovery:
    token: crypto.TokenInfo
    pump_from: datetime | None
    pump_pct: float
    window: tuple[datetime, datetime] | None
    scores: list[Score]
    buyers: list = field(default_factory=list)
    note: str = ""


def find_pump(chain_id: int, token: str, days: int) -> tuple[datetime | None, float]:
    """Самый сильный рост за `days` дней: от какой часовой свечи цена выросла сильнее всего за следующие 24 ч."""
    now = datetime.now(timezone.utc)
    cs = [c for c in hourly(chain_id, token, now - timedelta(days=days)) if c.time >= now - timedelta(days=days)]
    best, best_t = 0.0, None
    for i, c in enumerate(cs):
        if c.close <= 0:
            continue
        nxt = cs[i + 1:i + 25]
        if len(nxt) < 6:
            break
        r = max(x.high for x in nxt) / c.close - 1
        if r > best:
            best, best_t = r, c.time
    return best_t, best


def discover(key: str, query: str, progress=lambda *a: None, days: int = 14, max_wallets: int = 12) -> Discovery:
    q = query.strip()
    if q.lower().startswith("0x") and len(q) == 42:
        tokens = [crypto.TokenInfo(1, q.lower(), "token", "")]
    else:
        tokens = [t for t in crypto.resolve_token(q) if t.chain_id in crypto.GECKO_NET and crypto.chain_by_id(t.chain_id).free]
    if not tokens:
        raise crypto.ApiError(f"Couldn't find token “{q}” on Ethereum, Arbitrum or Polygon.")
    tok = tokens[0]
    progress(0, 0, f"Looking for the strongest rise of {tok.symbol} over {days} days…")
    t0, pct = find_pump(tok.chain_id, tok.contract, days)
    if not t0:
        raise crypto.ApiError(f"No price history for {tok.symbol} on DEX — nothing to compare with.")
    # кто покупал в 6 часов перед началом роста
    a, b = t0 - timedelta(hours=6), t0 + timedelta(minutes=30)
    center = a + (b - a) / 2
    wq = finder.WhaleQuery(ticker="" if tok.symbol == "token" else tok.symbol, contract=tok.contract,
                           when_local=center.replace(tzinfo=None), tz=0, tz_explicit=True,
                           chain_hint=tok.chain_id, window_min=int((b - a).total_seconds() // 120))
    progress(0, 0, f"Collecting buyers of {tok.symbol} before the rise…")
    wr = finder.find_whales(key, wq, progress, top=40, check=300)
    buyers = [w for w in wr.whales if w.kind.startswith("Buy") and "Bot" not in w.kind]
    ex = crypto.Explorer(key, tok.chain_id)
    scores = []
    for i, w in enumerate(buyers[:max_wallets], 1):
        progress(i, min(len(buyers), max_wallets), f"Scoring wallet {i} of {min(len(buyers), max_wallets)}…")
        try:
            s = score_wallet(ex, tok.chain_id, w.wallet)
        except crypto.ApiError as e:
            s = Score(w.wallet, tok.chain_id, verdict="Error", text=str(e)[:120])
        scores.append(s)
    order = {"Smart": 0, "Average": 1, "Not enough data": 2, "Mostly losing": 3, "Error": 4}
    scores.sort(key=lambda s: (order.get(s.verdict, 9), -(s.hits / s.judged if s.judged else 0)))
    note = "" if pct >= 0.2 else f"No strong rise (max +{pct * 100:.0f}% in 24 h) — conclusions are weaker."
    return Discovery(tok, t0, pct, (a, b), scores, buyers, note)


# ---------------------------------------------------------------- связанные кошельки

@dataclass
class Link:
    a: str
    b: str
    why: str
    strong: bool = True


@dataclass
class Clusters:
    groups: list[list[str]]
    links: list[Link]
    funders: dict[str, list]
    skipped: list[str] = field(default_factory=list)   # общие источники, которые НЕ считаем связью (биржи и т.п.)


def _shared_ok(ex: crypto.Explorer, chain_id: int, f: str, cache: dict) -> tuple[bool, str]:
    """Можно ли считать общий источник денег признаком одного владельца: не биржа, не мост, не роутер, не «раздатчик»."""
    if f in cache:
        return cache[f]
    tag = owner.label(chain_id, f)
    if tag:
        res = (False, f"{tag} — a shared service, not counted as a link")
    elif ex.is_contract(f):
        res = (False, "unlabeled contract (bridge/router?) — not counted as a link")
    else:
        n = owner._txcount(ex, f)
        res = (n < 5000, f"{n} outgoing transactions" + ("" if n < 5000 else " — looks like a service, not counted as a link"))
    cache[f] = res
    return res


def cluster(ex: crypto.Explorer, chain_id: int, addrs: list[str], progress=lambda *a: None) -> Clusters:
    """Связи между кошельками: (1) первые деньги пришли с одного и того же частного адреса,
    (2) один кошелёк напрямую пополнял другой или переводил ему токены."""
    addrs = list(dict.fromkeys(x.lower() for x in addrs if x))
    sset = set(addrs)
    parent = {x: x for x in addrs}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    links: list[Link] = []
    funders: dict[str, list] = {}
    for i, a in enumerate(addrs, 1):
        progress(i, len(addrs) * 2, f"Where the first funds came from: {i}/{len(addrs)}…")
        funders[a] = owner._funders(ex, a, n=3)
    # прямые переводы между кошельками из списка
    for i, a in enumerate(addrs, 1):
        progress(len(addrs) + i, len(addrs) * 2, f"Transfers between wallets: {i}/{len(addrs)}…")
        for f, _, _ in funders[a]:
            if f in sset and f != a:
                links.append(Link(f, a, "sent it ETH directly"))
        try:
            rows, _ = ex.token_transfers(address=a, sort="desc", max_rows=1000)
        except crypto.ApiError:
            rows = []
        for t in rows:
            s, r = t.sender.lower(), t.receiver.lower()
            if s == a and r in sset and r != a:
                links.append(Link(a, r, f"sent it {t.token} ({t.time:%d.%m.%Y})"))
    # общий источник денег
    by_src: dict[str, list[str]] = {}
    for a, fs in funders.items():
        for f, _, _ in fs:
            if f not in sset:
                by_src.setdefault(f, []).append(a)
    cache: dict = {}
    skipped = []
    for f, group in by_src.items():
        group = list(dict.fromkeys(group))
        if len(group) < 2:
            continue
        ok, why = _shared_ok(ex, chain_id, f, cache)
        if not ok:
            skipped.append(f"{f} ({why})")
            continue
        times = {a: next((w for s_, _, w in funders[a] if s_ == f), None) for a in group}
        stamps = {w.replace(microsecond=0) for w in times.values() if w}
        batch = len(stamps) == 1 and len(group) > 1
        txt = (f"first funds from {f[:10]}… ({why})" +
               (f"; all {len(group)} funded in one batch {next(iter(stamps)).astimezone():%d.%m.%Y %H:%M:%S}"
                if batch else f"; the same address also funded {len(group) - 1} from the list"))
        for x in group[1:]:
            links.append(Link(group[0], x, txt))
    # одинаковые ссылки — один раз
    uniq: dict[tuple, Link] = {}
    for ln in links:
        uniq.setdefault((min(ln.a, ln.b), max(ln.a, ln.b), ln.why.split(" (")[0]), ln)
    links = list(uniq.values())
    for ln in links:
        parent[find(ln.a)] = find(ln.b)
    groups: dict[str, list[str]] = {}
    for a in addrs:
        groups.setdefault(find(a), []).append(a)
    return Clusters([g for g in groups.values() if len(g) > 1], links, funders, skipped)


@dataclass
class Linked:
    address: str
    relation: str
    when: datetime | None
    amount: float


def linked_wallets(ex: crypto.Explorer, chain_id: int, address: str, progress=lambda *a: None,
                   limit: int = 40) -> tuple[list[Linked], list[str]]:
    """Кошельки, вероятно, того же владельца: «братья» (их пополнял тот же частный источник) и «дети»
    (новые кошельки, которые этот адрес сам пополнял одними из первых)."""
    a = address.lower()
    notes: list[str] = []
    out: dict[str, Linked] = {}
    cache: dict = {}
    progress(0, 0, "Finding where the first funds came from…")
    for f, amt, when in owner._funders(ex, a, n=2):
        ok, why = _shared_ok(ex, chain_id, f, cache)
        if not ok:
            notes.append(f"Source {f[:10]}…: {why}.")
            continue
        progress(0, 0, f"Who else was funded by {f[:10]}…")
        try:
            rows = ex._get(module="account", action="txlist", address=f, startblock=0, endblock=99999999,
                           page=1, offset=1000, sort="asc")
        except crypto.ApiError:
            rows = []
        for t in rows if isinstance(rows, list) else []:
            to = (t.get("to") or "").lower()
            if (t.get("from") or "").lower() == f and to and to != a and int(t.get("value") or 0) > 0 \
                    and t.get("isError", "0") == "0" and to not in out:
                out[to] = Linked(to, f"same funding source {f[:10]}… ({why})",
                                 datetime.fromtimestamp(int(t["timeStamp"]), timezone.utc), int(t["value"]) / 1e18)
    progress(0, 0, "Finding wallets it created and funded itself…")
    try:
        rows = ex._get(module="account", action="txlist", address=a, startblock=0, endblock=99999999,
                       page=1, offset=1000, sort="asc")
    except crypto.ApiError:
        rows = []
    sent = []
    for t in rows if isinstance(rows, list) else []:
        to = (t.get("to") or "").lower()
        if (t.get("from") or "").lower() == a and to and int(t.get("value") or 0) > 0 and t.get("isError", "0") == "0":
            sent.append((to, datetime.fromtimestamp(int(t["timeStamp"]), timezone.utc), int(t["value"]) / 1e18))
    checked = 0
    for to, when, amt in sent:
        if to in out or checked >= 20:
            continue
        checked += 1
        if ex.is_contract(to) or owner.label(chain_id, to):
            continue
        first = [x[0] for x in owner._funders(ex, to, n=2)]
        if a in first:
            out[to] = Linked(to, "this wallet was one of its first funders", when, amt)
    res = sorted(out.values(), key=lambda x: x.when or datetime.min.replace(tzinfo=timezone.utc))
    return res[:limit], notes


# ---------------------------------------------------------------- новые токены

@dataclass
class NewToken:
    symbol: str
    name: str
    contract: str
    pool: str
    dex: str
    created: datetime
    reserve: float
    vol1h: float
    buys1h: int
    sells1h: int
    price: float
    change1h: float | None
    creator: str = ""
    creator_pct: float | None = None
    verified: bool | None = None
    first_buyers: list = field(default_factory=list)    # [(адрес, кол-во, время)]
    flags: list = field(default_factory=list)


def new_tokens(chain_id: int = 1, min_reserve: float = 20_000, pages: int = 5) -> list[NewToken]:
    net = crypto.GECKO_NET[chain_id]
    out: list[NewToken] = []
    base = base_contracts(chain_id)
    for page in range(1, pages + 1):
        try:
            d = crypto._gecko(f"/networks/{net}/new_pools?page={page}&include=base_token,quote_token")
        except (crypto.ApiError, OSError, ValueError):
            break
        toks = {x["id"]: x["attributes"] for x in d.get("included", [])}
        for p in d.get("data") or []:
            at = p["attributes"]
            reserve = float(at.get("reserve_in_usd") or 0)
            if reserve < min_reserve:
                continue
            rel = p["relationships"]
            side = "base_token"
            b = toks.get(rel["base_token"]["data"]["id"]) or {}
            if b.get("address", "").lower() in base:        # «новый» токен — тот, что не валюта пары
                side = "quote_token"
                b = toks.get(rel["quote_token"]["data"]["id"]) or {}
            if not b or b.get("address", "").lower() in base:
                continue
            tx1 = (at.get("transactions") or {}).get("h1") or {}
            ch = (at.get("price_change_percentage") or {}).get("h1")
            price = at.get("base_token_price_usd") if side == "base_token" else at.get("quote_token_price_usd")
            out.append(NewToken(b.get("symbol", "?"), b.get("name", ""), b["address"].lower(), at["address"].lower(),
                                (rel.get("dex") or {}).get("data", {}).get("id", ""),
                                datetime.fromisoformat(at["pool_created_at"].replace("Z", "+00:00")), reserve,
                                float((at.get("volume_usd") or {}).get("h1") or 0), int(tx1.get("buys") or 0),
                                int(tx1.get("sells") or 0), float(price or 0),
                                float(ch) if ch not in (None, "") else None))
        if len(d.get("data") or []) < 20:
            break
    uniq: dict[str, NewToken] = {}
    for t in sorted(out, key=lambda x: -x.reserve):
        uniq.setdefault(t.contract, t)
    return sorted(uniq.values(), key=lambda x: x.created, reverse=True)


def inspect_token(ex: crypto.Explorer, chain_id: int, t: NewToken, watched: dict[str, str],
                  n_buyers: int = 15) -> NewToken:
    """Создатель и его доля, открыт ли код, первые покупатели (и есть ли среди них ваши «умные» кошельки)."""
    try:
        cr = ex._get(module="contract", action="getcontractcreation", contractaddresses=t.contract)[0]
        t.creator = cr["contractCreator"].lower()
    except (crypto.ApiError, IndexError, KeyError, TypeError):
        pass
    try:
        src = ex._get(module="contract", action="getsourcecode", address=t.contract)[0]
        t.verified = bool(src.get("SourceCode"))
    except (crypto.ApiError, IndexError, TypeError):
        pass
    if t.creator:
        try:
            sup = int(ex._get(module="stats", action="tokensupply", contractaddress=t.contract))
            bal = int(ex._get(module="account", action="tokenbalance", contractaddress=t.contract,
                              address=t.creator, tag="latest"))
            if sup:
                t.creator_pct = bal / sup * 100
        except (crypto.ApiError, ValueError, TypeError):
            pass
    try:
        rows, _ = ex.token_transfers(contract=t.contract, sort="asc", max_rows=1000)
    except crypto.ApiError:
        rows = []
    pools = {t.pool} | finder.KNOWN_VAULTS
    by_tx: dict[str, list] = {}
    for x in rows:
        by_tx.setdefault(x.hash, []).append(x)
    seen = set()
    for h, ts in sorted(by_tx.items(), key=lambda kv: kv[1][0].block):
        if not any(x.sender.lower() in pools for x in ts):
            continue
        net: dict[str, float] = {}
        for x in ts:
            net[x.receiver.lower()] = net.get(x.receiver.lower(), 0) + x.amount
            net[x.sender.lower()] = net.get(x.sender.lower(), 0) - x.amount
        cand = [(a, v) for a, v in net.items() if v > 0 and a not in pools and a != ZERO]
        if not cand:
            continue
        a, v = max(cand, key=lambda z: z[1])
        if a in seen:
            continue
        seen.add(a)
        t.first_buyers.append((a, v, ts[0].time))
        if len(t.first_buyers) >= n_buyers:
            break
    age_h = (datetime.now(timezone.utc) - t.created).total_seconds() / 3600
    smart_in = [watched[a] or a[:10] for a, _, _ in t.first_buyers if a in watched]
    if smart_in:
        t.flags.append("★ your wallets among the first buyers: " + ", ".join(smart_in))
    if t.buys1h >= 10 and t.sells1h == 0:
        t.flags.append("many buys and no sells in an hour — it may be impossible to sell (honeypot)")
    if t.creator_pct is not None and t.creator_pct >= 20:
        t.flags.append(f"creator holds {t.creator_pct:.0f}% of supply")
    if t.verified is False:
        t.flags.append("contract code not verified")
    if t.creator and t.creator in {a for a, _, _ in t.first_buyers}:
        t.flags.append("the creator is among the first buyers")
    if age_h < 1:
        t.flags.append("pool is less than an hour old")
    return t


# ---------------------------------------------------------------- слежка: новые сделки кошелька

def latest_block(ex: crypto.Explorer) -> int:
    return int(ex._get(module="proxy", action="eth_blockNumber"), 16)


@dataclass
class Signal:
    time: datetime
    address: str
    chain_id: int
    side: str
    token: str
    contract: str
    amount: float
    paid: str
    hash: str
    usd: float | None = None
    new_token: bool = False
    pool_age_h: float | None = None


def poll_wallet(ex: crypto.Explorer, chain_id: int, address: str, from_block: int) -> tuple[list[Signal], int]:
    """Сделки кошелька, начиная с блока `from_block`. Возвращает (сигналы, последний просмотренный блок)."""
    rows, _ = ex.token_transfers(address=address, start=from_block, sort="asc", max_rows=1000)
    if not rows:
        return [], from_block - 1
    last = max(r.block for r in rows)
    sigs = []
    for tr in trades_of(ex, chain_id, address, rows):
        if tr.side not in ("buy", "sell"):
            continue
        s = Signal(tr.time, address.lower(), chain_id, tr.side, tr.token, tr.contract, tr.amount, tr.paid, tr.hash)
        pool, _, created = top_pool(chain_id, tr.contract)
        if created:
            s.pool_age_h = (datetime.now(timezone.utc) - created).total_seconds() / 3600
            s.new_token = s.pool_age_h < 72
        exact = entry_price(tr)              # для покупки — сколько заплатил, для продажи — сколько получил
        if exact:
            s.usd = exact * tr.amount                     # точно: сколько он заплатил
        else:
            cs = hourly(chain_id, tr.contract, tr.time - timedelta(hours=2)) if pool else []
            p = crypto._close_at(cs, tr.time) if cs else None
            s.usd = tr.amount * p if p else None
        sigs.append(s)
    sigs.sort(key=lambda x: x.time)
    return sigs, last
