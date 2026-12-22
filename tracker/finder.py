"""Поиск аккаунта покупателя: только по данным со скриншота, без участия человека.
Сам перебирает сети и часовые пояса, потом считает влияние покупки на цену."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import crypto, links, ocr

BOND_HINTS = ("B/E", "Due ", "purchase", "$100,001", "$250,001", "$1,001")


@dataclass
class Clues:
    """Что удалось узнать о покупке."""
    hash: str = ""
    address: str = ""          # адрес кошелька (если прислали его)
    symbol: str = ""
    contract: str = ""
    amount: float | None = None
    usd: float | None = None
    when_local: datetime | None = None   # время как на скриншоте (часовой пояс неизвестен)
    chain_hint: int | None = None
    is_bonds: bool = False
    ocr_text: str = ""
    used_nova: bool = False

    def missing(self) -> list[str]:
        if self.hash:
            return []
        out = []
        if not (self.amount or self.usd):
            out.append("amount")
        if not self.when_local:
            out.append("date and time")
        if not (self.symbol or self.contract):
            out.append("token")
        return out

    def describe(self) -> str:
        parts = []
        if self.hash:
            parts.append(f"hash {self.hash[:10]}…")
        if self.amount:
            parts.append(f"{fmt(self.amount)} {self.symbol or 'tokens'}")
        elif self.usd:
            parts.append(f"${fmt(self.usd)}" + (f" in {self.symbol}" if self.symbol else ""))
        elif self.symbol:
            parts.append(self.symbol)
        if self.when_local:
            parts.append(self.when_local.strftime("%d.%m.%Y %H:%M:%S"))
        if self.chain_hint:
            parts.append(crypto.chain_by_id(self.chain_hint).name)
        return ", ".join(parts)

    def merge(self, other: "Clues") -> None:
        for k in ("hash", "address", "symbol", "contract", "amount", "usd", "when_local", "chain_hint"):
            v = getattr(other, k)
            if v:
                setattr(self, k, v)


def fmt(v: float) -> str:
    if v is None:
        return "—"
    if abs(v) >= 1000:
        s = f"{v:,.2f}"
    elif abs(v) >= 1:
        s = f"{v:,.4f}".rstrip("0").rstrip(".")
    else:
        s = f"{v:.6g}"
    return s.replace(",", " ")


def _known_symbol(sym: str) -> str:
    sym = sym.upper()
    sym = {"WETH": "ETH", "WBTC": "BTC", "WBNB": "BNB"}.get(sym, sym)
    for toks in crypto.TOKENS.values():
        for name in toks:
            if crypto.token_symbol(name).upper() == sym or name.split()[0].upper() == sym:
                return sym
    return ""


def clues_from_text(text: str) -> Clues:
    """Разбор текста: со скриншота или того, что человек написал в чат."""
    c = Clues(ocr_text=text)
    f = crypto.extract_fields(text)
    if f["hashes"]:
        c.hash = f["hashes"][0]
    for a in f["addresses"]:
        known = [cid for cid, toks in crypto.TOKENS.items() if a in toks.values()]
        if known:
            c.contract = a
            c.chain_hint = c.chain_hint or known[0]
            for name, addr in crypto.TOKENS[known[0]].items():
                if addr == a:
                    c.symbol = crypto.token_symbol(name).upper()
        elif not c.address:
            c.address = a
    for v, s in f["amounts"]:
        k = _known_symbol(s)
        if k:
            c.amount, c.symbol = v, k
            break
    if not c.amount:
        toks = [(v, s) for v, s in f["amounts"] if s not in ("USD",)]
        if toks:
            c.amount, c.symbol = toks[0][0], toks[0][1].upper()
    if f["usd"]:
        c.usd = f["usd"][0]
    if f["datetimes"]:
        c.when_local = f["datetimes"][0]
    else:
        # «21:03» или «21:03:47» без даты — считаем, что сегодня
        m = re.search(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?!\d)", text)
        if m:
            now = datetime.now()
            c.when_local = now.replace(hour=int(m.group(1)), minute=int(m.group(2)),
                                       second=int(m.group(3) or 0), microsecond=0)
    low = text.lower()
    for ch in crypto.CHAINS:
        if ch.name.split()[0].lower() in low:
            c.chain_hint = ch.id
            break
    c.is_bonds = sum(h in text for h in BOND_HINTS) >= 3 and not c.hash
    return c


def clues_from_image(path: str, progress, force_nova: bool = False) -> Clues:
    progress(0, 0, "Reading the screenshot…")
    pages = ocr.read_file(path)
    text = pages[0].text() if pages else ""
    c = clues_from_text(text)
    if c.is_bonds:
        return c
    if force_nova or c.missing():
        models = links.nova_models()
        model = links.pick_model(models, vision=True) if models else ""
        if model:
            progress(0, 0, "Double-checking with Nova AI…")
            try:
                n = links.nova_read_image(model, Path(path).read_bytes())
            except links.NovaError:
                n = None
            if n and n.get("kind") == "bonds":
                c.is_bonds = True
                return c
            if n and n.get("kind") == "crypto":
                c.used_nova = True
                extra = Clues()
                if n.get("tx_hash") and len(str(n["tx_hash"])) == 66:
                    extra.hash = str(n["tx_hash"]).lower()
                if n.get("token_contract") and len(str(n["token_contract"])) == 42:
                    extra.contract = str(n["token_contract"]).lower()
                if n.get("token"):
                    extra.symbol = str(n["token"]).upper()
                try:
                    extra.amount = float(n["amount"]) if n.get("amount") else None
                    extra.usd = float(n["usd"]) if n.get("usd") else None
                except (TypeError, ValueError):
                    pass
                if n.get("datetime"):
                    try:
                        extra.when_local = datetime.fromisoformat(str(n["datetime"]))
                    except ValueError:
                        pass
                net = str(n.get("network") or "").lower()
                for ch in crypto.CHAINS:
                    if net and ch.name.split()[0].lower() in net:
                        extra.chain_hint = ch.id
                # то, что прочитал встроенный распознаватель, точнее — Nova только дополняет
                for k in ("hash", "contract", "symbol", "amount", "usd", "when_local", "chain_hint"):
                    if not getattr(c, k) and getattr(extra, k):
                        setattr(c, k, getattr(extra, k))
    return c


# ------------------------------------------------------------------ сам поиск

@dataclass
class Found:
    matches: list[crypto.Match]
    chain: crypto.Chain
    tz: int | None = None
    total: int = 0
    truncated: bool = False
    amount_tokens: float | None = None
    note: str = ""
    by_hash: bool = False
    initiator: str = ""
    transfers: list[crypto.Transfer] = field(default_factory=list)
    impact: dict | None = None


def chains_order(hint: int | None) -> list[crypto.Chain]:
    first = [crypto.chain_by_id(hint)] if hint else []
    rest = [c for c in crypto.CHAINS if c.id != hint]
    return first + [c for c in rest if c.free] + [c for c in rest if not c.free]


def tz_order(first: int | None = None) -> list[int]:
    local = int(round(datetime.now().astimezone().utcoffset().total_seconds() / 3600))
    order = ([first] if first is not None else []) + [local, 0, 2, 3, 1, -5, -4, 8, 9, -8, -7, -6, 4, 5, 7, 10, -3]
    return list(dict.fromkeys(order))


def contract_for(chain: crypto.Chain, clues: Clues) -> str:
    if clues.contract and (clues.chain_hint in (None, chain.id)):
        return clues.contract
    for name, addr in crypto.TOKENS.get(chain.id, {}).items():
        if crypto.token_symbol(name).upper() == clues.symbol.upper() or name.split()[0].upper() == clues.symbol.upper():
            return addr
    return ""


def find(key: str, clues: Clues, progress, window_min: int = 15, tol_pct: float = 1.0,
         tz_first: int | None = None) -> Found:
    if clues.hash:
        return find_by_hash(key, clues.hash, clues.chain_hint, progress)
    miss = clues.missing()
    if miss:
        raise ValueError("Missing data: " + ", ".join(miss))
    errors, best = [], None
    now = datetime.now(timezone.utc)
    for ch in chains_order(clues.chain_hint):
        contract = contract_for(ch, clues)
        if not contract:
            continue
        ex = crypto.Explorer(key, ch.id)
        for tz in tz_order(tz_first):
            when = (clues.when_local - timedelta(hours=tz)).replace(tzinfo=timezone.utc)
            if when > now:
                continue
            tzl = f"UTC{tz:+d}" if tz else "UTC"
            progress(0, 0, f"Searching {ch.name}, time in {tzl}…")
            amt, tol, note = clues.amount, tol_pct, ""
            try:
                if not amt and clues.usd:
                    amt, price = crypto.usd_to_tokens(clues.symbol, when, clues.usd)
                    if price != 1.0:
                        tol = max(tol_pct, 2.0)
                        note = f"${fmt(clues.usd)} ≈ {fmt(amt)} {clues.symbol} at ${fmt(price)}. "
                found, truncated, total = ex.find_buyers(contract, when, window_min, amt, tol)
            except crypto.ApiError as e:
                errors.append(f"{ch.name}: {e}")
                break
            ranked = collapse_same_tx(ex, crypto.rank(found, amt, when, window_min, tol))
            res = Found(ranked, ch, tz, total, truncated, amt, note + f"Network {ch.name}, screenshot time — {tzl}.")
            if ranked and ranked[0].label in ("Exact", "High"):
                return res
            if ranked and best is None:
                best = res
    if best:
        return best
    msg = "No matching account in any network or time zone."
    if errors:
        msg += " Unavailable: " + "; ".join(errors[:3])
    raise crypto.ApiError(msg)


def collapse_same_tx(ex: crypto.Explorer, ranked: list) -> list:
    """Одна покупка часто проходит через несколько контрактов (пул → роутер → кошелёк) — это одна сделка.
    Внутри одной транзакции оставляем одного покупателя: того, кто её подписал, иначе конечного получателя."""
    groups: dict[str, list] = {}
    for m in ranked:
        groups.setdefault(m.t.hash, []).append(m)
    out, seen = [], set()
    for m in ranked:
        h = m.t.hash
        if h in seen:
            continue
        seen.add(h)
        g = groups[h]
        if len(g) == 1:
            out.append(m)
            continue
        pick = None
        if len(out) < 5:   # подписанта узнаём только для лучших вариантов — это лишний запрос
            try:
                signer = (ex.tx(h).get("from") or "").lower()
                pick = next((x for x in g if x.t.receiver.lower() == signer), None)
            except crypto.ApiError:
                pass
        if pick is None:
            senders = {x.t.sender.lower() for x in g}
            ends = [x for x in g if x.t.receiver.lower() not in senders]
            if ends:
                pick = ends[0]
            else:
                counts: dict[str, int] = {}
                for x in g:
                    counts[x.t.receiver.lower()] = counts.get(x.t.receiver.lower(), 0) + 1
                pick = max(g, key=lambda x: counts[x.t.receiver.lower()])
        best = min(g, key=lambda x: (x.amount_diff_pct, x.time_diff_s))
        out.append(crypto.Match(pick.t, best.amount_diff_pct, best.time_diff_s, best.label))
    return out


def find_by_hash(key: str, h: str, hint: int | None, progress) -> Found:
    errors = []
    for ch in chains_order(hint):
        progress(0, 0, f"Looking for the transaction on {ch.name}…")
        try:
            r = crypto.Explorer(key, ch.id).lookup_tx(h)
        except crypto.ApiError as e:
            errors.append(f"{ch.name}: {e}")
            continue
        ts = r["transfers"]
        buy = [t for t in ts if t.token.upper() not in crypto.STABLES] or ts
        matches = [crypto.Match(t, 0.0, 0.0, "Exact") for t in buy]
        return Found(matches, ch, None, len(ts), False, None, f"Network {ch.name}.", True, r["initiator"], ts)
    raise crypto.ApiError("No transaction with this hash was found in any available network.")


def add_impact(key: str, found: Found, progress) -> None:
    """Состав сделки и движение цены вокруг неё (15-минутные свечи)."""
    if not found.matches:
        return
    m = found.matches[0]
    if not found.transfers:
        progress(0, 0, "Reading the trade details…")
        r = crypto.Explorer(key, found.chain.id).lookup_tx(m.t.hash)
        found.transfers = r["transfers"]
        found.initiator = r["initiator"]
    progress(0, 0, "Building the 15-minute price chart…")
    try:
        found.impact = crypto.price_impact(found.transfers, m.t.receiver, found.chain.id, m.t.time, m.t)
    except (crypto.ApiError, OSError, KeyError, ValueError) as e:
        found.impact = {"kind": "error", "text": f"Couldn't get the price chart: {e}"}
    if not found.impact.get("usd") and m.t.token.upper() in crypto.STABLES:
        found.impact["usd"] = m.t.amount


# ================================================================ крупные покупки по времени и монете

_STOP = {"UTC", "GMT", "MSK", "МСК", "USD", "AM", "PM", "ETHEREUM", "ARBITRUM", "POLYGON", "КТО", "КУПИЛ", "КРУПНУЮ",
         "КРУПНАЯ", "ПОКУПКА", "ПОКУПКУ", "ВРЕМЯ", "СЕГОДНЯ", "ВЧЕРА", "МИН", "МИНУТ", "НАЙДИ", "КИТ", "КИТЫ", "В", "И",
         "WHO", "SOLD", "BOUGHT", "BUY", "SELL", "SELLS", "BUYS", "LAST", "PAST", "MIN", "MINS", "MINUTES", "HOUR",
         "HOURS", "TODAY", "YESTERDAY", "FIND", "WHALE", "WHALES", "BIG", "LARGE", "THE", "OVER", "OF", "AT", "AND", "IN"}


@dataclass
class WhaleQuery:
    ticker: str = ""
    contract: str = ""
    when_local: datetime | None = None
    tz: int = 0
    tz_explicit: bool = False
    chain_hint: int | None = None
    window_min: int = 15
    side: str = "buy"            # «buy» — кто купил, «sell» — кто продал
    relative: str = ""           # «последние 15 мин» — если время задано относительно «сейчас»


SELL_WORDS = re.compile(r"прода|продал|сброс|слил|сливал|dump|sold|sell", re.I)
_RU_ENDINGS = ("АМИ", "ОВ", "ОМ", "ЕЙ", "АМ", "АХ", "А", "У", "Е", "Ы", "И", "Ю", "Я")


def _name_key(w: str) -> str:
    """«биткоина» → «БИТКОИН», «теслы» → «ТЕСЛА»: падежи названий монет и компаний."""
    W = w.upper()
    if W in crypto.STOCK_NAMES or W in crypto.COIN_NAMES:
        return W
    for e in _RU_ENDINGS:
        if W.endswith(e) and len(W) - len(e) >= 3:
            base = W[: -len(e)]
            for cand in (base, base + "А", base + "Я"):
                if cand in crypto.STOCK_NAMES or cand in crypto.COIN_NAMES:
                    return cand
    return ""


def _relative(low: str) -> tuple[int, str] | None:
    """"last 15 minutes", "past hour", "in the last 2 hours", "right now" (and the Russian forms) → window in minutes."""
    m = re.search(r"(?:за\s+|in\s+the\s+|over\s+the\s+)?(?:последн\w*\s+|last\s+|past\s+)?(\d{1,3})\s*"
                  r"(мин\w*|min\w*|m\b|ч\b|час\w*|hours?\b|hrs?\b|h\b)", low)
    if m and re.search(r"последн|\bза\s+\d|\blast\b|\bpast\b", low):
        n = int(m.group(1)) * (60 if m.group(2).startswith(("ч", "h")) else 1)
        n = max(1, min(360, n))
        return n, (f"last {n // 60} h" if n >= 60 and n % 60 == 0 else f"last {n} min")
    if re.search(r"последн\w*\s+(час|часа)\b|\b(last|past)\s+hour\b", low):
        return 60, "last hour"
    if re.search(r"\b(сейчас|только что|прямо сейчас|right now|just now)\b", low):
        return 15, "last 15 min"
    return None


def whale_query(text: str) -> WhaleQuery:
    """«TSLA 09.12.2026 16:30», «кто купил много PEPE сегодня в 21:15 UTC», «тесла вчера 18:00 ±30 мин»."""
    c = clues_from_text(text)
    q = WhaleQuery(contract=c.contract, when_local=c.when_local, chain_hint=c.chain_hint)
    low = text.lower()
    if SELL_WORDS.search(low) and not re.search(r"купил|покуп|bought|buy", low):
        q.side = "sell"
    rel = _relative(low)
    if rel and not crypto.extract_fields(text)["datetimes"] and not re.search(r"\b\d{1,2}:\d{2}", low):
        n, q.relative = rel
        now = datetime.now()
        q.window_min = max(1, (n + 1) // 2)                       # окно ±n/2 вокруг середины отрезка
        q.when_local = now - timedelta(minutes=n / 2)
        q.tz = int(round(datetime.now().astimezone().utcoffset().total_seconds() / 3600))
    if ("вчера" in low or "yesterday" in low) and q.when_local and not q.relative and not crypto.extract_fields(text)["datetimes"]:
        q.when_local -= timedelta(days=1)
    m = re.search(r"(?:utc|gmt)\s*([+-]\s*\d{1,2})", low)
    if m:
        q.tz, q.tz_explicit = int(m.group(1).replace(" ", "")), True
    elif re.search(r"\b(utc|gmt)\b", low):
        q.tz, q.tz_explicit = 0, True
    elif re.search(r"\b(мск|msk)\b", low):
        q.tz, q.tz_explicit = 3, True
    elif not q.relative:
        q.tz = int(round(datetime.now().astimezone().utcoffset().total_seconds() / 3600))
    m = re.search(r"±\s*(\d{1,3})\s*(?:мин|min)|\+-\s*(\d{1,3})\s*(?:мин|min)|(?:окно|window)\s*(\d{1,3})", low)
    if m:
        q.window_min = max(1, min(120, int(next(g for g in m.groups() if g))))
    if c.symbol and c.symbol.upper() not in _STOP:
        q.ticker = c.symbol.upper()
    if not q.ticker:
        for w in re.findall(r"[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё0-9.]{1,14}", text):
            W = w.upper()
            key = _name_key(w)
            if key:
                q.ticker = key
                break
            if W not in _STOP and re.fullmatch(r"[A-Z][A-Za-z0-9.]{1,11}", w) and any(ch.isupper() for ch in w[1:] + w[0]):
                if w.isupper() or w.endswith(("on", "x")):
                    q.ticker = W
                    break
    return q


@dataclass
class Whale:
    wallet: str
    amount: float        # самая крупная разовая покупка
    usd: float | None
    count: int           # сколько покупок за окно
    first: datetime      # время самой крупной покупки
    tx: str              # её хеш
    kind: str            # «Покупка» / «Покупка через роутер» / «Выпуск Ondo» / «Перевод (вывод с биржи?)»
    total: float = 0.0   # всего купил за окно
    total_usd: float | None = None
    sold: float = 0.0    # продал/погасил за то же окно (у ботов и маркет-мейкеров — много)
    signer: str = ""     # кто подписал транзакцию (если не сам покупатель — смарт-кошелёк, релейер)
    paid: str = ""       # чем заплатил, если это видно в транзакции точно («5 000 USDT»)


@dataclass
class WhaleResult:
    token: crypto.TokenInfo
    when_utc: datetime
    tz: int
    window_min: int
    total_transfers: int
    truncated: bool
    whales: list
    candles15: list
    source: str
    checked: int
    price_src: str = ""
    side: str = "buy"


def _price_series(token: crypto.TokenInfo, start: datetime, end: datetime):
    """Цена токена около времени покупки: минутные свечи → 15-минутные за ±6 ч → текущая цена (≈)."""
    sym = token.binance or ("" if token.is_stock else token.symbol.upper())
    for minutes, pad in ((1, timedelta(0)), (15, timedelta(hours=6))):
        try:
            c, src = crypto._candles_any(sym, token.chain_id, token.contract, start - pad,
                                         min(datetime.now(timezone.utc), end + pad), minutes)
            if c:
                return c, src
        except (crypto.ApiError, OSError, KeyError, ValueError):
            pass
    try:
        net = crypto.GECKO_NET[token.chain_id]
        p = float(crypto._gecko(f"/networks/{net}/tokens/{token.contract}")["data"]["attributes"]["price_usd"])
        return [crypto.Candle(start, p, p, p, p, 0.0)], "current price (≈)"
    except (crypto.ApiError, OSError, KeyError, ValueError, TypeError):
        return [], ""


KNOWN_VAULTS = {  # общие хранилища бирж: Uniswap v4 PoolManager, Balancer V2/V3 Vault
    "0x000000000004444c5dc75cb358380d2e3de08a90", "0xba12222222228d8ba445958a75a0704d566bf2c8",
    "0xba1333333333a1ba1108e8412f11850a5c319ba9",
}


def dex_pools(token: crypto.TokenInfo) -> set[str]:
    """Адреса пулов, где торгуется токен (GeckoTerminal) + общие хранилища DEX."""
    out = set(KNOWN_VAULTS)
    net = crypto.GECKO_NET.get(token.chain_id)
    if not net:
        return out
    for page in (1, 2, 3):
        try:
            d = crypto._gecko(f"/networks/{net}/tokens/{token.contract}/pools?page={page}")
        except (crypto.ApiError, OSError, ValueError):
            break
        rows = d.get("data") or []
        for p_ in rows:
            addr = (p_.get("attributes") or {}).get("address", "").lower()
            if re.fullmatch(r"0x[0-9a-f]{40}", addr):
                out.add(addr)
        if len(rows) < 20:
            break
    return out


def find_whales(key: str, q: WhaleQuery, progress, top: int = 20, check: int = 150) -> WhaleResult:
    if not q.when_local:
        raise ValueError("No time given. Example: TSLA 09.12.2026 16:30")
    if not (q.ticker or q.contract):
        raise ValueError("No coin or stock given. Example: PEPE 09.12.2026 16:30")
    progress(0, 0, f"Looking up token {q.ticker or q.contract}…")
    if q.contract:
        tokens = [crypto.TokenInfo(q.chain_hint or 1, q.contract.lower(), q.ticker or "token", q.ticker or "")]
    else:
        tokens = [t for t in crypto.resolve_token(q.ticker, q.chain_hint) if crypto.chain_by_id(t.chain_id).free]
    if not tokens:
        raise crypto.ApiError(f"Couldn't find “{q.ticker}” on Ethereum, Arbitrum or Polygon. Regular exchange-listed stocks "
                              "are not on-chain — only their tokenized versions (TSLAon, NVDAx…) can be searched.")
    token = tokens[0]
    when = (q.when_local - timedelta(hours=q.tz)).replace(tzinfo=timezone.utc)
    ex = crypto.Explorer(key, token.chain_id)
    progress(0, 0, f"Collecting all transfers of {token.symbol} within ±{q.window_min} min…")
    transfers, truncated, total = ex.find_buyers(token.contract, when, q.window_min, None, 0, progress)
    if not transfers:
        raise crypto.ApiError(f"Within ±{q.window_min} min of {when:%d.%m.%Y %H:%M} UTC there were no transfers of {token.symbol}.")
    stable = token.symbol.upper() in crypto.STABLES
    c1, price_src = ([], "") if stable else _price_series(token, when - timedelta(minutes=q.window_min + 5),
                                                   min(datetime.now(timezone.utc), when + timedelta(minutes=q.window_min + 5)))
    def usd_of(t):
        if stable:
            return t.amount
        p = crypto._close_at(c1, t.time) or (c1[0].close if c1 else None)
        return t.amount * p if p else None
    by_tx: dict[str, list] = {}
    for t in transfers:
        by_tx.setdefault(t.hash, []).append(t)
    ranked = sorted(by_tx.items(), key=lambda kv: -max(x.amount for x in kv[1]))[:check]
    ZERO = "0x" + "0" * 40
    progress(0, 0, "Finding the token's liquidity pools…")
    pools = dex_pools(token)
    stables = {addr.lower(): (lbl, 18 if (lbl == "DAI" or token.chain_id == 56) else 6)
               for lbl, addr in crypto.TOKENS.get(token.chain_id, {}).items() if lbl in ("USDT", "USDC", "DAI")}
    agg: dict[str, Whale] = {}
    sell = q.side == "sell"
    sold: dict[str, float] = {}      # для покупателей — сколько продали; для продавцов — сколько купили (по ВСЕМ сделкам окна)
    for ts_all in by_tx.values():
        net_all: dict[str, float] = {}
        for t in ts_all:
            net_all[t.sender.lower()] = net_all.get(t.sender.lower(), 0.0) - t.amount
            net_all[t.receiver.lower()] = net_all.get(t.receiver.lower(), 0.0) + t.amount
        big = max(t.amount for t in ts_all)
        if not sell:
            if not any(t.receiver.lower() in pools or t.receiver.lower() == ZERO for t in ts_all):
                continue
            for a_, v in net_all.items():
                if a_ not in pools and a_ != ZERO and v < -0.01 * big:
                    sold[a_] = sold.get(a_, 0.0) - v
        else:
            if not any(t.sender.lower() in pools or t.sender.lower() == ZERO for t in ts_all):
                continue
            for a_, v in net_all.items():
                if a_ not in pools and a_ != ZERO and v > 0.01 * big:
                    sold[a_] = sold.get(a_, 0.0) + v
    for i, (h, ts) in enumerate(ranked, 1):
        progress(i, len(ranked), f"Analyzing the largest trades: {i} of {len(ranked)}…")
        # итог по каждому адресу внутри транзакции: сколько токена у него осталось
        net: dict[str, float] = {}
        from_market = False      # покупка: токен пришёл из пула или выпущен; продажа: ушёл в пул или сожжён
        minted = False
        for t in ts:
            s_, r_ = t.sender.lower(), t.receiver.lower()
            net[s_] = net.get(s_, 0.0) - t.amount
            net[r_] = net.get(r_, 0.0) + t.amount
            if (r_ if sell else s_) in pools:
                from_market = True
            if (r_ if sell else s_) == ZERO:
                from_market = minted = True
        holders = {a_: v for a_, v in net.items() if a_ not in pools and a_ != ZERO}
        biggest = max(t.amount for t in ts)
        if not holders:
            continue
        if sell:
            buyer, amount = min(holders.items(), key=lambda kv: kv[1])     # продавец: у него убыло больше всех
            amount = -amount
        else:
            buyer, amount = max(holders.items(), key=lambda kv: kv[1])
        if amount <= 0.01 * biggest:
            continue                           # арбитраж/маршрутизация: у участников ничего не осталось
        try:
            tx = ex.tx(h)
            signer = (tx.get("from") or "").lower()
            rec = ex.receipt(h)
        except crypto.ApiError:
            continue
        if str(rec.get("status", "0x1")) not in ("0x1", "1"):
            continue                           # транзакция не прошла
        # чем заплатили: стейблкоины, ушедшие от покупателя или подписанта в этой же транзакции
        spent: dict[str, float] = {}
        for lg in rec.get("logs", []):
            tp = lg.get("topics", [])
            c_ = (lg.get("address") or "").lower()
            if c_ in stables and len(tp) == 3 and tp[0].lower() == crypto.TRANSFER_TOPIC:
                fr = "0x" + (tp[2] if sell else tp[1])[-40:]        # продажа: стейблы, ПРИШЕДШИЕ продавцу
                if fr.lower() in (buyer, signer):
                    lbl, dec = stables[c_]
                    spent[lbl] = spent.get(lbl, 0.0) + int(lg.get("data") or "0x0", 16) / 10 ** dec
        ref = max(ts, key=lambda t: t.amount)
        when_tx = ref.time
        u0 = usd_of(ref)
        market = u0 * amount / ref.amount if u0 is not None and ref.amount else None
        u, paid = market, ""
        if spent:
            exact = sum(spent.values())
            # стейблы в сложной сделке могли уйти на другие части маршрута — доверяем, только если сходится с рынком
            if market is None or 0.75 <= exact / market <= 1.25:
                u, paid = exact, " + ".join(f"{fmt(v)} {k}" for k, v in spent.items())
        if sell:
            if not from_market:
                kind = "Transfer (to an exchange or another wallet)"
            elif minted:
                kind = "Sell to issuer (redemption)"
            elif buyer == signer:
                kind = "Sell on DEX"
            else:
                kind = "Sell on DEX (smart wallet)" if ex.is_contract(buyer) else "Sell on DEX (via aggregator)"
        elif not from_market:
            kind = "Transfer (exchange withdrawal?)"
        elif minted:
            kind = "Buy from issuer (mint)"
        elif buyer == signer:
            kind = "Buy on DEX"
        else:
            kind = "Buy on DEX (smart wallet)" if ex.is_contract(buyer) else "Buy on DEX (via aggregator)"
        w = agg.get(buyer)
        if w is None:
            agg[buyer] = Whale(buyer, amount, u, 1, when_tx, h, kind, amount, u, 0.0, signer, paid)
            continue
        w.count += 1
        w.total += amount
        w.total_usd = (w.total_usd or 0) + (u or 0) if (w.total_usd is not None or u is not None) else None
        if amount > w.amount:
            w.amount, w.usd, w.first, w.tx, w.kind, w.signer, w.paid = amount, u, when_tx, h, kind, signer, paid
    real = ("Sell",) if sell else ("Buy",)
    for w in agg.values():
        w.sold = sold.get(w.wallet, 0.0)
        if w.sold >= 0.5 * w.total and w.kind.startswith(real):
            w.kind = ("Bot / market maker (bought ≥ half of what it sold)" if sell else
                      "Bot / market maker (sold ≥ half of what it bought)")
    whales = sorted(agg.values(), key=lambda w: (not w.kind.startswith(real),
                                                 -(w.usd if w.usd is not None else w.amount)))[:top]
    progress(0, 0, "Building the 15-minute chart…")
    try:
        sym = token.binance or ("" if token.is_stock else token.symbol.upper())
        c15, src = crypto._candles_any(sym, token.chain_id, token.contract, when - timedelta(hours=6),
                                       min(datetime.now(timezone.utc), when + timedelta(hours=6)), 15)
    except crypto.ApiError:
        c15, src = [], ""
    return WhaleResult(token, when, q.tz, q.window_min, total, truncated, whales, c15, src, len(ranked), price_src,
                       q.side)
