"""Кто стоит за аккаунтом/ботом и что он держит. Только данные блокчейна и официальные метки обозревателя."""
from __future__ import annotations

import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import crypto

EXPLORER_SITE = {1: "https://etherscan.io", 42161: "https://arbiscan.io", 137: "https://polygonscan.com",
                 56: "https://bscscan.com", 8453: "https://basescan.org", 10: "https://optimistic.etherscan.io",
                 59144: "https://lineascan.build"}
_LABELS: dict[tuple, str] = {}
_last_label = 0.0
EXCHANGE_WORDS = ("binance", "okx", "okex", "coinbase", "kraken", "bybit", "bitfinex", "kucoin", "gate.io", "huobi",
                  "htx", "bitget", "mexc", "crypto.com", "gemini", "bitstamp", "upbit", "bithumb", "robinhood",
                  "fixedfloat", "changenow", "bitvavo", "poloniex", "deribit", "lbank", "whitebit", "bingx")


def label(chain_id: int, address: str) -> str:
    """Официальная публичная метка адреса на обозревателе (Etherscan и т. п.); пусто, если метки нет."""
    global _last_label
    address = address.lower()
    k = (chain_id, address)
    if k in _LABELS:
        return _LABELS[k]
    site = EXPLORER_SITE.get(chain_id)
    if not site:
        return ""
    wait = 1.0 - (time.monotonic() - _last_label)
    if wait > 0:
        time.sleep(wait)
    _last_label = time.monotonic()
    tag = ""
    try:
        req = urllib.request.Request(f"{site}/address/{address}", headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/131.0 Safari/537.36", "Accept": "text/html", "Accept-Language": "en-US,en"})
        html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
        m = re.search(r"<title>\s*(.*?)\s*</title>", html, re.S)
        title = re.sub(r"\s+", " ", m.group(1)) if m else ""
        # «OKX 25 | Address: 0x… | Etherscan» → «OKX 25»; без метки заголовок начинается с «Address»
        first = title.split("|")[0].strip()
        if first and not first.lower().startswith(("address", "contract", "token")):
            tag = first
    except (OSError, ValueError):
        tag = ""
    _LABELS[k] = tag
    return tag


def is_exchange(tag: str) -> bool:
    t = tag.lower()
    return any(re.search(r"(^|[^a-z])" + re.escape(w) + r"($|[^a-z])", t) for w in EXCHANGE_WORDS)


@dataclass
class Node:
    address: str
    role: str                 # «создатель бота», «оператор», «пополнил …»
    tag: str = ""
    contract: bool = False
    txs: int = 0
    when: datetime | None = None
    amount: str = ""
    parent: str = ""


@dataclass
class OwnerTrace:
    address: str
    chain_id: int
    is_contract: bool
    tag: str = ""
    contract_name: str = ""
    nodes: list = field(default_factory=list)
    exchanges: list = field(default_factory=list)   # (метка, адрес, через кого)
    common_roots: list = field(default_factory=list)  # (адрес, к скольким ключевым адресам ведёт)
    bot_like: bool = False
    note: str = ""
    services: list = field(default_factory=list)   # другие адреса с официальными метками (не биржи)


def _txcount(ex: crypto.Explorer, a: str) -> int:
    try:
        return int(ex._get(module="proxy", action="eth_getTransactionCount", address=a, tag="latest"), 16)
    except (crypto.ApiError, ValueError, TypeError):
        return 0


def _funders(ex: crypto.Explorer, a: str, n: int = 2) -> list[tuple[str, float, datetime]]:
    """Первые, кто прислал этому адресу ETH (обычные и внутренние переводы)."""
    out = []
    for action in ("txlist", "txlistinternal"):
        try:
            rows = ex._get(module="account", action=action, address=a, startblock=0, endblock=99999999,
                           page=1, offset=200, sort="asc")
        except crypto.ApiError:
            continue
        for t in rows if isinstance(rows, list) else []:
            if (t.get("to") or "").lower() == a and int(t.get("value") or 0) > 0 and t.get("isError", "0") == "0":
                out.append(((t["from"] or "").lower(), int(t["value"]) / 1e18,
                            datetime.fromtimestamp(int(t["timeStamp"]), timezone.utc)))
    out.sort(key=lambda x: x[2])
    seen, res = set(), []
    for f in out:
        if f[0] not in seen and f[0] != a:
            seen.add(f[0])
            res.append(f)
        if len(res) >= n:
            break
    return res


def trace_owner(ex: crypto.Explorer, chain_id: int, address: str, progress=lambda *a: None,
                depth: int = 4) -> OwnerTrace:
    a = address.lower()
    is_c = ex.is_contract(a)
    tr = OwnerTrace(a, chain_id, is_c, label(chain_id, a))
    keys: list[tuple[str, str]] = []     # (адрес, роль)
    if is_c:
        progress(0, 0, "Ищу, кто создал контракт…")
        try:
            src = ex._get(module="contract", action="getsourcecode", address=a)[0]
            tr.contract_name = src.get("ContractName") or ""
        except (crypto.ApiError, IndexError, TypeError):
            pass
        try:
            cr = ex._get(module="contract", action="getcontractcreation", contractaddresses=a)[0]
            creator = cr["contractCreator"].lower()
            when = datetime.fromtimestamp(int(cr.get("timestamp") or 0), timezone.utc) if cr.get("timestamp") else None
            tr.nodes.append(Node(creator, "создатель контракта", label(chain_id, creator), ex.is_contract(creator),
                                 _txcount(ex, creator), when, parent=a))
            keys.append((creator, "создатель контракта"))
            # адрес, вписанный при создании (часто владелец/админ)
            tail = (cr.get("creationBytecode") or "")[-64:]
            if re.fullmatch(r"0{24}[0-9a-f]{40}", tail or ""):
                cand = "0x" + tail[-40:]
                if int(cand, 16) > 0xFFFFFFFF and cand not in (creator, a) and _txcount(ex, cand) > 0:
                    tr.nodes.append(Node(cand, "адрес из параметров создания контракта",
                                         label(chain_id, cand), ex.is_contract(cand), _txcount(ex, cand), parent=a))
                    keys.append((cand, "из параметров создания"))
        except (crypto.ApiError, IndexError, KeyError, TypeError, ValueError):
            pass
        progress(0, 0, "Смотрю, кто управляет контрактом…")
        try:
            rows = ex._get(module="account", action="txlist", address=a, startblock=0, endblock=99999999,
                           page=1, offset=1000, sort="desc")
            cnt: dict[str, int] = {}
            for t in rows if isinstance(rows, list) else []:
                if (t.get("to") or "").lower() == a:
                    cnt[t["from"].lower()] = cnt.get(t["from"].lower(), 0) + 1
            total = sum(cnt.values()) or 1
            for op, n in sorted(cnt.items(), key=lambda kv: -kv[1])[:3]:
                if n < 5 or any(op == k for k, _ in keys):
                    continue
                tr.nodes.append(Node(op, f"оператор (отправил {n} из последних {total} вызовов)",
                                     label(chain_id, op), False, _txcount(ex, op), parent=a))
                keys.append((op, "оператор"))
            tr.bot_like = total >= 100
        except crypto.ApiError:
            pass
    else:
        n = _txcount(ex, a)
        tr.bot_like = n > 5000
        keys.append((a, "сам аккаунт"))
    # кто пополнял ключевые адреса — поднимаемся до биржи или известной метки
    reach: dict[str, set] = {}
    shown: set = set()
    for k_addr, k_role in keys:
        frontier = [(k_addr, 0)]
        seen = {k_addr}
        while frontier:
            cur, d = frontier.pop(0)
            if d >= depth:
                continue
            progress(0, 0, f"Откуда пришли деньги на {cur[:10]}… (шаг {d + 1})")
            for f_addr, val, when in _funders(ex, cur):
                if f_addr in seen or int(f_addr, 16) == 0:
                    continue
                seen.add(f_addr)
                tag = label(chain_id, f_addr)
                reach.setdefault(f_addr, set()).add(k_addr)
                if (f_addr, cur) not in shown:
                    shown.add((f_addr, cur))
                    tr.nodes.append(Node(f_addr, f"пополнил {cur[:10]}…", tag, ex.is_contract(f_addr),
                                         _txcount(ex, f_addr), when, f"{val:.4f} ETH", cur))
                if tag and is_exchange(tag):
                    if all(e[1] != f_addr for e in tr.exchanges):
                        tr.exchanges.append((tag, f_addr, k_addr))
                    continue          # дальше биржи цепочку не проследить
                if tag:
                    continue          # известный сервис — тоже конец цепочки
                frontier.append((f_addr, d + 1))
    if len(keys) > 1:
        tr.common_roots = sorted(((r, len(s)) for r, s in reach.items() if len(s) > 1), key=lambda x: -x[1])
    tr.services = sorted({(n.tag, n.address) for n in tr.nodes if n.tag and not is_exchange(n.tag)})
    if tr.exchanges:
        ex_names = sorted({e[0] for e in tr.exchanges})
        tr.note = ("Деньги на ключевые адреса пришли с биржи: " + ", ".join(ex_names) + ". Кто владелец по паспорту, "
                   "знает только биржа — публично это не раскрывается.")
    elif tr.common_roots:
        tr.note = "Ключевые адреса финансировались из одного источника — это одна группа/владелец."
    else:
        tr.note = "Явной связи с биржей или известным сервисом в первых шагах не найдено."
    return tr


# ---------------------------------------------------------------- что держит аккаунт

@dataclass
class Holding:
    symbol: str
    name: str
    contract: str
    amount: float
    price: float | None
    value: float | None
    kind: str          # «Акция (токен)», «Стейблкоин», «Крипта»
    reserve: float = 0.0       # сколько $ в пулах токена (ликвидность)
    unreliable: bool = False   # цена есть, но ликвидности мало — в итог не считаем
    src: str = "GeckoTerminal"  # откуда цена (и подтверждена ли второй площадкой)


MIN_RESERVE_USD = 25_000


def _looks_spam(symbol: str, name: str) -> bool:
    txt = symbol + name
    # буквы-двойники (армянская «Ս», кириллическая «Т» вместо латиницы) — признак поддельного токена
    return (any(ord(ch) > 0x7F for ch in symbol) or any(ord(ch) > 0x2000 for ch in name)
            or "http" in txt.lower() or ".com" in txt.lower()
            or "claim" in txt.lower() or "visit" in txt.lower())


def holdings(ex: crypto.Explorer, chain_id: int, address: str, transfers: list, progress=lambda *a: None,
             max_tokens: int = 200) -> tuple[list[Holding], list[Holding], float, int]:
    """(с надёжной ценой, остальные, всего $, сколько токенов проверено)."""
    a = address.lower()
    seen: dict[str, crypto.Transfer] = {}
    for t in transfers:                      # от новых к старым: берём последние затронутые токены
        c = t.contract.lower()
        if c and c not in seen:
            seen[c] = t
        if len(seen) >= max_tokens:
            break
    out: list[Holding] = []
    items = list(seen.items())
    for i, (c, t) in enumerate(items, 1):
        progress(i, len(items), f"Проверяю баланс {t.token} ({i} из {len(items)})…")
        try:
            raw = int(ex._get(module="account", action="tokenbalance", contractaddress=c, address=a, tag="latest"))
        except (crypto.ApiError, ValueError, TypeError):
            continue
        if raw <= 0 or _looks_spam(t.token, t.token_name):
            continue
        amt = raw / 10 ** t.decimals if t.decimals else float(raw)
        kind = ("Стейблкоин" if t.token.upper() in crypto.STABLES | {"CRVUSD", "USD1", "GHO", "FRAX", "RLUSD"} else
                "Акция (токен)" if crypto._is_stock_token(t.token, t.token_name) else "Крипта")
        out.append(Holding(t.token, t.token_name, c, amt, None, None, kind))
    # цены — GeckoTerminal; цене верим, только если в пулах токена достаточно денег (иначе её легко накрутить)
    net = crypto.GECKO_NET.get(chain_id)
    if net and out:
        for i in range(0, len(out), 30):
            part = out[i:i + 30]
            try:
                d = crypto._gecko(f"/networks/{net}/tokens/multi/" + ",".join(h.contract for h in part))
                info = {x["attributes"]["address"].lower(): x["attributes"] for x in d.get("data") or []}
            except (crypto.ApiError, OSError, ValueError, KeyError):
                info = {}
            for h in part:
                a_ = info.get(h.contract.lower()) or {}
                try:
                    p = float(a_.get("price_usd") or 0)
                    reserve = float(a_.get("total_reserve_in_usd") or 0)
                except (TypeError, ValueError):
                    p, reserve = 0.0, 0.0
                if p <= 0:
                    continue
                h.price = p
                h.reserve = reserve
                if reserve >= MIN_RESERVE_USD:
                    h.value = h.amount * p
                else:
                    h.unreliable = True
    # вторая цена — DexScreener: если источники расходятся больше чем на 5 %, цене не верим
    if out:
        dex = crypto.dexscreener_prices(chain_id, [h.contract for h in out if h.contract])
        for h in out:
            d = dex.get(h.contract.lower())
            if not d:
                continue
            dp, dl = d
            if h.price is None:
                if dl >= MIN_RESERVE_USD:              # GeckoTerminal цены не знает — берём DexScreener
                    h.price, h.reserve, h.value, h.src = dp, dl, h.amount * dp, "DexScreener"
                continue
            if crypto.prices_agree(h.price, dp):
                h.src = "GeckoTerminal = DexScreener"
            elif h.value is not None:
                h.value, h.unreliable = None, True
                h.kind += f" · цены расходятся (GeckoTerminal ${h.price:.6g}, DexScreener ${dp:.6g})"
    try:
        bal = ex.native_balance(a)
    except crypto.ApiError:
        bal = 0.0
    if bal:
        native = crypto.chain_by_id(chain_id).native
        price = None
        try:
            now = datetime.now(timezone.utc)
            c = crypto.klines(f"{native}USDT", now - timedelta(minutes=5), now, "1m")
            price = c[-1].close if c else None
        except crypto.ApiError:
            pass
        out.append(Holding(native, f"{native} (основная монета сети)", "", bal, price,
                           bal * price if price else None, "Крипта"))
    official = {v.lower() for v in crypto.TOKENS.get(chain_id, {}).values()}
    priced, other = [], []
    for h in out:
        fake_stable = h.kind == "Стейблкоин" and h.contract and h.contract not in official and h.price is None
        if h.value is not None and h.value >= 0.01 and not fake_stable:
            priced.append(h)
        else:
            if fake_stable:
                h.kind = "Поддельный стейблкоин?"
            elif h.unreliable:
                h.kind += " · цена ненадёжна (мало ликвидности)"
            other.append(h)
    priced.sort(key=lambda h: -(h.value or 0))
    total = sum(h.value for h in priced)
    return priced, other, total, len(items)
