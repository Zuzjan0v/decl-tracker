"""Крипто-режим: разбор скриншота и поиск кошельков через Etherscan API V2
(тот же движок, на котором работает blockscan.com)."""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

API_URL = "https://api.etherscan.io/v2/api"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


@dataclass(frozen=True)
class Chain:
    id: int
    name: str
    native: str
    free: bool              # работает без платного ключа
    source: str = "etherscan"   # откуда данные: etherscan · blockscout (без ключа) · rpc (узел сети, без ключа)


CHAINS = [
    Chain(1, "Ethereum", "ETH", True),
    Chain(42161, "Arbitrum One", "ETH", True),
    Chain(137, "Polygon", "POL", True),
    Chain(8453, "Base", "ETH", True, "rpc"),
    Chain(10, "Optimism", "ETH", True, "blockscout"),
    Chain(56, "BNB Smart Chain", "BNB", False),
    Chain(43114, "Avalanche C-Chain", "AVAX", False),
    Chain(59144, "Linea", "ETH", True),
]

# Открытые источники без ключа. Blockscout — тот же формат API, что у Etherscan; узлы сетей — JSON-RPC.
BLOCKSCOUT = {1: "https://eth.blockscout.com/api", 10: "https://explorer.optimism.io/api"}
RPC = {1: ["https://ethereum-rpc.publicnode.com"], 10: ["https://mainnet.optimism.io"],
       8453: ["https://base-rpc.publicnode.com", "https://mainnet.base.org"]}   # основной и запасной узел
SOURCE_NAMES = {"etherscan": "Etherscan", "blockscout": "Blockscout", "rpc": "network node (publicnode)"}
UA = {"User-Agent": "DeclTracker/1.0"}


def http_json(url: str, data: object = None, tries: int = 4, timeout: int = 40, what: str = "the data source"):
    """GET (или POST с JSON) с повторами при сбоях сети, 429 и 5xx."""
    body = json.dumps(data).encode() if data is not None else None
    headers = {**UA, **({"Content-Type": "application/json"} if body else {})}
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, data=body, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == tries - 1:
                raise ApiError(f"Connection error with {what}: HTTP {e.code}") from e
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            if attempt == tries - 1:
                raise ApiError(f"Can't reach {what}: {e}") from e
        time.sleep(1.5 * (attempt + 1))
    raise ApiError(f"Can't reach {what}")

# Популярные токены: адреса контрактов проверены по блокчейну (Ethereum, Arbitrum, Polygon)
TOKENS: dict[int, dict[str, str]] = {
    1: {"USDT": "0xdac17f958d2ee523a2206206994597c13d831ec7", "USDC": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
        "WETH (ETH)": "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2", "WBTC (BTC)": "0x2260fac5e5542a773aa44fbcfedf7c193bc2c599",
        "DAI": "0x6b175474e89094c44da98b954eedeac495271d0f", "LINK": "0x514910771af9ca656af840dff83e8264ecf986ca",
        "UNI": "0x1f9840a85d5af5bf1d1762f925bdaddc4201f984", "PEPE": "0x6982508145454ce325ddbe47a25d4ec3d2311933",
        "SHIB": "0x95ad61b0a150d79219dcf64e1e6cc01f0b64c4ce"},
    42161: {"USDT": "0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9", "USDC": "0xaf88d065e77c8cc2239327c5edb3a432268e5831",
            "WETH (ETH)": "0x82af49447d8a07e3bd95bd0d56f35241523fbab1", "ARB": "0x912ce59144191c1204e64559fe8253a0e49e6548"},
    137: {"USDT": "0xc2132d05d31c914a87c6611c10748aeb04b58e8f", "USDC": "0x3c499c542cef5e3811e1192ce70d8cc03d5c3359",
          "WETH (ETH)": "0x7ceb23fd6bc0add59e62ac25578270cff1b9f619"},
    56: {"USDT": "0x55d398326f99059ff775485246999027b3197955", "USDC": "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d",
         "WBNB (BNB)": "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c", "ETH": "0x2170ed0880ac9a755fd29b2688956bd959f933f8"},
    8453: {"USDC": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913", "WETH (ETH)": "0x4200000000000000000000000000000000000006"},
    10: {"USDT": "0x94b008aa00579c1307b0ef2c499ad98a8ce58e58", "USDC": "0x0b2c639c533813f4aa9d7837caf62653d097ff85",
         "WETH (ETH)": "0x4200000000000000000000000000000000000006"},
}


def token_symbol(label: str) -> str:
    """«WETH (ETH)» -> «ETH»: под каким тикером искать курс."""
    if "(" in label:
        return label.split("(")[1].rstrip(")").strip()
    return label.strip()


def chain_by_id(cid: int) -> Chain:
    return next(c for c in CHAINS if c.id == cid)


def blockscan_address_url(addr: str) -> str:
    return f"https://blockscan.com/address/{addr}"


def blockscan_tx_url(h: str) -> str:
    return f"https://blockscan.com/tx/{h}"


# ---------------------------------------------------------------- разбор скриншота

def _fix_hex(s: str) -> str:
    # типичные ошибки OCR внутри шестнадцатеричных строк
    return s[:2] + s[2:].translate(str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "i": "1", "S": "5"}))


HEX_CAND = re.compile(r"0[xX][0-9a-fA-FOoIl]{38,70}")
DT_PATTERNS = [
    (re.compile(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})[ T,]+(\d{1,2}):(\d{2})(?::(\d{2}))?"), "ymd"),
    (re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4}),?\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?"), "mdy"),
    (re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4}),?\s+(\d{1,2}):(\d{2})(?::(\d{2}))?"), "dmy"),
    (re.compile(r"([A-Z][a-z]{2})-(\d{1,2})-(\d{4})\s+(\d{1,2}):(\d{2}):(\d{2})\s*([AaPp][Mm])?"), "Mon-d-y"),
]
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
AMOUNT_RE = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*([A-Z][A-Z0-9]{1,9})\b")
USD_RE = re.compile(r"\$\s*([\d,]+(?:\.\d+)?)")
NOT_TOKENS = {"UTC", "GMT", "AM", "PM", "USD", "TX", "ID", "API", "PNG", "KB", "MB", "GWEI"}


def extract_fields(text: str) -> dict:
    hashes, addresses = [], []
    for m in HEX_CAND.finditer(text):
        s = _fix_hex(m.group(0))
        body = s[2:]
        if not re.fullmatch(r"[0-9a-fA-F]+", body):
            continue
        if len(body) == 64:
            hashes.append("0x" + body.lower())
        elif len(body) == 40:
            addresses.append("0x" + body.lower())
    dts: list[datetime] = []
    for pat, kind in DT_PATTERNS:
        for m in pat.finditer(text):
            try:
                g = m.groups()
                if kind == "ymd":
                    y, mo, d, hh, mi, ss = int(g[0]), int(g[1]), int(g[2]), int(g[3]), int(g[4]), int(g[5] or 0)
                    ap = None
                elif kind == "mdy":
                    mo, d, y, hh, mi, ss, ap = int(g[0]), int(g[1]), int(g[2]), int(g[3]), int(g[4]), int(g[5] or 0), g[6]
                elif kind == "dmy":
                    d, mo, y, hh, mi, ss = int(g[0]), int(g[1]), int(g[2]), int(g[3]), int(g[4]), int(g[5] or 0)
                    ap = None
                else:
                    mo = MONTHS.get(g[0].lower())
                    d, y, hh, mi, ss, ap = int(g[1]), int(g[2]), int(g[3]), int(g[4]), int(g[5]), g[6]
                if ap:
                    hh = hh % 12 + (12 if ap.lower() == "pm" else 0)
                dts.append(datetime(y, mo, d, hh, mi, ss))
            except (TypeError, ValueError):
                continue
    amounts = []
    for m in AMOUNT_RE.finditer(text):
        sym = m.group(2)
        if sym in NOT_TOKENS or sym.startswith("0X"):
            continue
        try:
            val = float(m.group(1).replace(",", "").replace(" ", ""))
        except ValueError:
            continue
        if val > 0:
            amounts.append((val, sym))
    usd = []
    for m in USD_RE.finditer(text):
        try:
            usd.append(float(m.group(1).replace(",", "")))
        except ValueError:
            pass
    uniq = lambda xs: list(dict.fromkeys(xs))  # noqa: E731
    hashes = uniq(hashes)
    return {
        "hashes": hashes,
        "addresses": [a for a in uniq(addresses) if not any(a[2:] in h for h in hashes)],
        "datetimes": uniq(dts),
        "amounts": uniq(amounts),
        "usd": uniq(usd),
    }


# ---------------------------------------------------------------- API

class ApiError(Exception):
    pass


@dataclass
class Transfer:
    time: datetime
    block: int
    hash: str
    sender: str
    receiver: str
    token: str
    token_name: str
    contract: str
    amount: float
    decimals: int = 18

    @staticmethod
    def from_api(r: dict) -> "Transfer":
        dec = int(r.get("tokenDecimal") or 0)
        return Transfer(
            time=datetime.fromtimestamp(int(r["timeStamp"]), tz=timezone.utc),
            block=int(r["blockNumber"]),
            hash=r["hash"],
            sender=r["from"],
            receiver=r["to"],
            token=r.get("tokenSymbol") or "?",
            token_name=r.get("tokenName") or "",
            contract=r.get("contractAddress") or "",
            amount=int(r["value"]) / (10 ** dec) if dec else float(int(r["value"])),
            decimals=dec,
        )


class Explorer:
    def __init__(self, api_key: str, chain_id: int, min_interval: float = 0.36):
        if not api_key:
            raise ApiError("No Etherscan API key. Get a free key at etherscan.io "
                           "(API Keys section) and paste it in Settings.")
        self.key = api_key.strip()
        self.chain = chain_id
        self.min_interval = min_interval
        self._last = 0.0
        known = [c for c in CHAINS if c.id == chain_id]
        self.source = known[0].source if known else "etherscan"
        self.used = {self.source}            # какие источники реально дали данные (для подписи в ответе)
        self._cache: dict = {}

    @property
    def source_text(self) -> str:
        return " + ".join(SOURCE_NAMES[s] for s in sorted(self.used))

    def _get(self, **params) -> object:
        if self.source == "rpc":
            return self._rpc_emulate(params)
        if self.source == "blockscout":
            return self._blockscout(params)
        try:
            return self._etherscan(**params)
        except ApiError as e:
            if self.chain not in BLOCKSCOUT or "Transaction not found" in str(e):
                raise
            try:                                   # Etherscan сбоит — те же данные из Blockscout
                res = self._blockscout(params)
            except ApiError:
                raise e from None
            self.used.add("blockscout")
            return res

    # --- Blockscout и узлы сетей (без ключа)
    def _wait(self, interval: float):
        w = interval - (time.monotonic() - self._last)
        if w > 0:
            time.sleep(w)
        self._last = time.monotonic()

    def rpc(self, method: str, args: list):
        if self.chain not in RPC:
            raise ApiError("No public node for this network")
        for attempt in range(4):
            self._wait(0.3)
            d, last = None, None
            for url in RPC[self.chain]:
                try:
                    d = http_json(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": args},
                                  what="the network node", tries=2)
                    break
                except ApiError as e:
                    last = e
            if d is None:
                if attempt < 3:
                    time.sleep(3.0 * (attempt + 1))
                    continue
                raise last
            err = d.get("error") if isinstance(d, dict) else None
            if not err:
                return d.get("result")
            msg = str(err.get("message", err))
            if "limit" in msg.lower() and "range" not in msg.lower() and "results" not in msg.lower() and attempt < 3:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise ApiError(f"Network node: {msg}")
        raise ApiError("Network node: rate limit exceeded")

    def _proxy_rpc(self, p: dict):
        a = p.get("action", "")
        if a in ("eth_getTransactionByHash", "eth_getTransactionReceipt"):
            return self.rpc(a, [p["txhash"]])
        if a in ("eth_getCode", "eth_getTransactionCount", "eth_getBalance"):
            return self.rpc(a, [p["address"], p.get("tag", "latest")])
        if a == "eth_blockNumber":
            return self.rpc(a, [])
        if a == "eth_call":
            return self.rpc(a, [{"to": p["to"], "data": p["data"]}, p.get("tag", "latest")])
        raise ApiError(f"Method {a} is not supported")

    def _blockscout(self, p: dict):
        if self.chain not in BLOCKSCOUT:
            raise ApiError("Blockscout isn't set up for this network")
        if p.get("module") == "proxy":
            return self._proxy_rpc(p)
        q = {k: v for k, v in p.items() if k not in ("chainid", "apikey")}
        self._wait(0.25)
        data = http_json(BLOCKSCOUT[self.chain] + "?" + urllib.parse.urlencode(q), what="Blockscout")
        if not isinstance(data, dict):
            raise ApiError("Blockscout: unexpected response")
        status, msg, res = data.get("status"), str(data.get("message") or ""), data.get("result")
        if status == "1" or (status is None and res is not None):
            if isinstance(res, dict) and "blockNumber" in res:          # getblocknobytime
                return res["blockNumber"]
            return res
        if "no " in msg.lower() and "found" in msg.lower() or res == []:
            return []
        raise ApiError(f"Blockscout: {msg or res}")

    def _meta(self, token: str) -> tuple[str, str, int]:
        """(символ, название, знаков после запятой) токена — прямо из контракта."""
        key = ("meta", token)
        if key not in self._cache:
            def call(sig):
                try:
                    return self.rpc("eth_call", [{"to": token, "data": sig}, "latest"]) or "0x"
                except ApiError:
                    return "0x"

            def text(h):
                b = bytes.fromhex(h[2:]) if len(h) > 2 else b""
                if len(b) >= 96:
                    off = int.from_bytes(b[:32], "big")
                    n = int.from_bytes(b[off:off + 32], "big")
                    b = b[off + 32:off + 32 + n]
                return b.rstrip(b"\0").decode("utf-8", "replace").strip()
            dec = call("0x313ce567")
            self._cache[key] = (text(call("0x95d89b41")) or "?", text(call("0x06fdde03")),
                                int(dec, 16) if len(dec) > 2 else 18)
        return self._cache[key]

    def _block_ts(self, n: int) -> int:
        key = ("bts", n)
        if key not in self._cache:
            b = self.rpc("eth_getBlockByNumber", [hex(n), False])
            if not b:
                raise ApiError(f"Block {n} not found")
            self._cache[key] = int(b["timestamp"], 16)
        return self._cache[key]

    def _block_by_ts(self, ts: int, closest: str) -> int:
        """Блок по времени: подбор по средней скорости блоков (3–6 запросов), затем точная доводка."""
        hi = int(self.rpc("eth_blockNumber", []), 16)
        t_hi = self._block_ts(hi)
        if t_hi <= ts:
            return hi
        lo = max(1, hi - 200_000)
        t_lo = self._block_ts(lo)
        while t_lo > ts and lo > 1:                     # отодвигаем левую границу, пока она не раньше ts
            lo = max(1, lo - (hi - lo))
            t_lo = self._block_ts(lo)
        if t_lo > ts:
            return lo
        while hi - lo > 1:                              # инвариант: ts(lo) <= ts < ts(hi)
            g = lo + int((ts - t_lo) * (hi - lo) / max(1, t_hi - t_lo))
            g = min(hi - 1, max(lo + 1, g))
            tg = self._block_ts(g)
            if tg <= ts:
                lo, t_lo = g, tg
            else:
                hi, t_hi = g, tg
            if hi - lo > 64:                            # интерполяция может ползти — помогаем делением пополам
                m = (lo + hi) // 2
                tm = self._block_ts(m)
                if tm <= ts:
                    lo, t_lo = m, tm
                else:
                    hi, t_hi = m, tm
        if closest == "before" or t_lo == ts:
            return lo
        return hi

    def _logs(self, token: str, start: int, end: int) -> list[dict]:
        """Все Transfer-события токена в диапазоне блоков, кусками (узел ограничивает размер ответа)."""
        out: list[dict] = []
        step, a = 5000, start
        while a <= end:
            b = min(end, a + step - 1)
            try:
                logs = self.rpc("eth_getLogs", [{"fromBlock": hex(a), "toBlock": hex(b), "address": token,
                                                 "topics": [TRANSFER_TOPIC]}])
            except ApiError as e:
                m = re.search(r"range (\d+)-(\d+)", str(e))
                if m and int(m.group(2)) >= a:
                    step = max(1, int(m.group(2)) - a + 1)
                    continue
                if ("results" in str(e) or "range" in str(e)) and step > 1:
                    step = max(1, step // 2)
                    continue
                raise
            out += logs or []
            a = b + 1
            if len(logs or []) < 5000 and step < 5000:
                step = min(5000, step * 2)
        return out

    def _rpc_emulate(self, p: dict):
        """Сеть без Etherscan: те же ответы, что у Etherscan, но из событий блокчейна через открытый узел."""
        mod, act = p.get("module"), p.get("action")
        name = chain_by_id(self.chain).name
        if mod == "proxy":
            return self._proxy_rpc(p)
        if mod == "block" and act == "getblocknobytime":
            return self._block_by_ts(int(p["timestamp"]), p.get("closest", "before"))
        if mod == "account" and act == "balance":
            return str(int(self.rpc("eth_getBalance", [p["address"], "latest"]), 16))
        if mod == "account" and act == "tokenbalance":
            data = "0x70a08231" + p["address"].lower()[2:].rjust(64, "0")
            return str(int(self.rpc("eth_call", [{"to": p["contractaddress"], "data": data}, "latest"]) or "0x0", 16))
        if mod == "stats" and act == "tokensupply":
            return str(int(self.rpc("eth_call", [{"to": p["contractaddress"], "data": "0x18160ddd"}, "latest"]) or "0x0", 16))
        if mod == "account" and act == "tokentx":
            token = (p.get("contractaddress") or "").lower()
            if not token:
                raise ApiError(f"{name}: a public node doesn't return wallet history (a paid key is needed). "
                               "Search by coin and time works on this network.")
            latest = int(self.rpc("eth_blockNumber", []), 16)
            start, end = int(p.get("startblock") or 0), min(int(p.get("endblock") or latest), latest)
            if start <= 0 or end - start > 400_000:
                raise ApiError(f"{name}: the time range is too large for a public node — narrow the window.")
            ck = ("tx", token, start, end)
            if ck not in self._cache:
                sym, nm, dec = self._meta(token)
                rows = []
                for lg in self._logs(token, start, end):
                    tp = lg.get("topics") or []
                    if len(tp) != 3 or lg.get("removed"):
                        continue                                 # NFT (4 темы) и отменённые записи — не переводы токена
                    ts = int(lg["blockTimestamp"], 16) if lg.get("blockTimestamp") else self._block_ts(int(lg["blockNumber"], 16))
                    rows.append({"timeStamp": str(ts), "blockNumber": str(int(lg["blockNumber"], 16)),
                                 "hash": lg["transactionHash"], "from": "0x" + tp[1][-40:], "to": "0x" + tp[2][-40:],
                                 "contractAddress": token, "value": str(int(lg.get("data") or "0x0", 16)),
                                 "tokenSymbol": sym, "tokenName": nm, "tokenDecimal": str(dec),
                                 "_k": (int(lg["blockNumber"], 16), int(lg.get("logIndex") or "0x0", 16))})
                rows.sort(key=lambda r: r["_k"])
                self._cache[ck] = rows
            rows = self._cache[ck]
            addr = (p.get("address") or "").lower()
            if addr:
                rows = [r for r in rows if addr in (r["from"].lower(), r["to"].lower())]
            if p.get("sort") == "desc":
                rows = rows[::-1]
            page, off = int(p.get("page") or 1), int(p.get("offset") or 1000)
            return rows[(page - 1) * off: page * off]
        raise ApiError(f"{name}: this data ({act}) isn't available without a paid key.")

    def _etherscan(self, **params) -> object:
        params = {"chainid": self.chain, **params, "apikey": self.key}
        url = API_URL + "?" + urllib.parse.urlencode(params)
        for attempt in range(4):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "DeclTracker/1.0"})
                with urllib.request.urlopen(req, timeout=40) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt == 3:
                    raise ApiError(f"Can't reach Etherscan: {e}") from e
                time.sleep(1.5)
                continue
            if "jsonrpc" in data:  # proxy-методы
                if data.get("error"):
                    raise ApiError(str(data["error"].get("message", data["error"])))
                res = data.get("result")
                if isinstance(res, str) and "rate limit" in res.lower():
                    time.sleep(1.2)
                    continue
                return res
            status, msg, res = data.get("status"), data.get("message", ""), data.get("result")
            if status == "1":
                return res
            text = res if isinstance(res, str) else msg
            if "no transactions found" in msg.lower() or "no records found" in msg.lower() or res == []:
                return []
            if isinstance(text, str) and "rate limit" in text.lower():
                time.sleep(1.2)
                continue
            raise ApiError(f"Etherscan: {text or msg}")
        raise ApiError("Etherscan: rate limit exceeded, try again later")

    # --- базовые вызовы
    def block_by_time(self, ts: int, closest: str = "before") -> int:
        return int(self._get(module="block", action="getblocknobytime", timestamp=ts, closest=closest))

    def token_transfers(self, *, address: str = "", contract: str = "", start: int = 0,
                        end: int = 99999999, sort: str = "asc", max_rows: int = 10000,
                        progress=None) -> tuple[list[Transfer], bool]:
        """Переводы токенов. Возвращает (список, обрезано_ли_по_лимиту)."""
        out: list[Transfer] = []
        offset = min(1000, max_rows)
        page = 1
        while len(out) < max_rows:
            params = dict(module="account", action="tokentx", startblock=start, endblock=end,
                          page=page, offset=offset, sort=sort)
            if address:
                params["address"] = address
            if contract:
                params["contractaddress"] = contract
            rows = self._get(**params)
            if not isinstance(rows, list):
                raise ApiError(f"Unexpected response: {rows}")
            out += [Transfer.from_api(r) for r in rows]
            if progress:
                progress(len(out), max_rows, f"Transfers loaded: {len(out)}")
            if len(rows) < offset:
                return out, False
            page += 1
            if page * offset > 10000:  # жёсткий предел API
                return out, True
        return out[:max_rows], True

    def token_transfers_all(self, contract: str, start: int, end: int, progress=None, _depth: int = 0) -> list[Transfer]:
        """ВСЕ переводы токена в диапазоне блоков: если упёрлись в лимит API (10 000), делим диапазон пополам."""
        rows, truncated = self.token_transfers(contract=contract, start=start, end=end, progress=progress)
        if not truncated:
            return rows
        if end <= start or _depth > 12:
            raise ApiError(f"Block {start} has more than 10,000 transfers — the API cannot return them all.")
        mid = (start + end) // 2
        if progress:
            progress(0, 0, f"More than 10,000 transfers — loading in parts (blocks {start}–{end})…")
        return (self.token_transfers_all(contract, start, mid, progress, _depth + 1)
                + self.token_transfers_all(contract, mid + 1, end, progress, _depth + 1))

    def _proxy_obj(self, action: str, txhash: str):
        """proxy-методы иногда отвечают строкой (перегрузка) — повторяем, пока не придёт объект."""
        for attempt in range(4):
            res = self._get(module="proxy", action=action, txhash=txhash)
            if res is None or isinstance(res, dict):
                return res
            time.sleep(1.0 + attempt)
        raise ApiError(f"Etherscan didn't return the transaction data: {str(res)[:120]}")

    def tx(self, txhash: str) -> dict:
        res = self._proxy_obj("eth_getTransactionByHash", txhash)
        if not res:
            raise ApiError("Transaction not found on this network. Check the hash and the network.")
        return res

    def receipt(self, txhash: str) -> dict:
        return self._proxy_obj("eth_getTransactionReceipt", txhash) or {}

    def native_balance(self, address: str) -> float:
        return int(self._get(module="account", action="balance", address=address, tag="latest")) / 1e18

    # --- сценарии
    def lookup_tx(self, txhash: str) -> dict:
        txhash = txhash.strip().lower()
        tx = self.tx(txhash)
        block = int(tx["blockNumber"], 16) if tx.get("blockNumber") else 0
        initiator = tx["from"].lower()
        transfers, _ = self.token_transfers(address=initiator, start=block, end=block, max_rows=1000)
        transfers = [t for t in transfers if t.hash.lower() == txhash]
        if not transfers:
            # переводы могли идти не на инициатора (например, через смарт-кошелёк) — смотрим логи
            rec = self.receipt(txhash)
            addrs = set()
            for lg in rec.get("logs", []):
                tp = lg.get("topics", [])
                if len(tp) == 3 and tp[0].lower() == TRANSFER_TOPIC:
                    addrs.add("0x" + tp[2][-40:])
            for a in list(addrs)[:5]:
                more, _ = self.token_transfers(address=a, start=block, end=block, max_rows=1000)
                transfers += [t for t in more if t.hash.lower() == txhash]
            seen = set()
            transfers = [t for t in transfers if not ((k := (t.sender, t.receiver, t.contract, t.amount)) in seen or seen.add(k))]
        return {
            "hash": txhash,
            "initiator": initiator,
            "to": (tx.get("to") or "").lower(),
            "block": block,
            "native_value": int(tx.get("value", "0x0"), 16) / 1e18,
            "transfers": transfers,
        }

    def is_contract(self, address: str) -> bool:
        """Контракт (пул, роутер, биржевой контракт) или обычный кошелёк человека."""
        address = address.lower()
        cache = self.__dict__.setdefault("_code_cache", {})
        if address not in cache:
            code = str(self._get(module="proxy", action="eth_getCode", address=address, tag="latest") or "0x")
            # 0xef0100… — обычный кошелёк с делегированием (EIP-7702), это всё ещё человек
            cache[address] = len(code) > 2 and not code.lower().startswith("0xef0100")
        return cache[address]

    def find_buyers(self, contract: str, when_utc: datetime, window_min: int, amount: float | None,
                    tolerance_pct: float, progress=None) -> tuple[list[Transfer], bool, int]:
        """Ищет переводы токена около указанного времени с похожей суммой.
        Возвращает (совпадения, обрезано_ли, всего_просмотрено)."""
        ts = int(when_utc.timestamp())
        now = int(time.time())
        t_from, t_to = max(0, ts - window_min * 60), ts + window_min * 60
        if t_from >= now:
            raise ApiError("That time is in the future — check the date and time zone.")
        start = self.block_by_time(t_from, "after")
        # свежая покупка: конец окна в будущем — берём всё до последнего блока
        end = self.block_by_time(min(t_to, now - 5), "before")
        transfers = self.token_transfers_all(contract, start, end, progress)
        truncated = False
        transfers = [t for t in transfers if t_from <= t.time.timestamp() <= t_to]
        if amount:
            lo, hi = amount * (1 - tolerance_pct / 100), amount * (1 + tolerance_pct / 100)
            matched = [t for t in transfers if lo <= t.amount <= hi]
        else:
            matched = transfers
        matched.sort(key=lambda t: abs(t.time.timestamp() - ts))
        return matched, truncated, len(transfers)

    def wallet_activity(self, address: str, max_rows: int = 2000, progress=None) -> dict:
        address = address.strip().lower()
        transfers, truncated = self.token_transfers(address=address, sort="desc", max_rows=max_rows,
                                                    progress=progress)
        try:
            bal = self.native_balance(address)
        except ApiError:
            bal = None
        # сводка: какие токены кошелёк чаще всего получал (покупал)
        summary: dict[str, dict] = {}
        for t in transfers:
            if t.receiver.lower() != address:
                continue
            s = summary.setdefault(t.contract, {"token": t.token, "name": t.token_name, "count": 0,
                                                "amount": 0.0, "last": t.time})
            s["count"] += 1
            s["amount"] += t.amount
            s["last"] = max(s["last"], t.time)
        top = sorted(summary.values(), key=lambda s: (-s["count"], -s["last"].timestamp()))
        return {"address": address, "transfers": transfers, "truncated": truncated,
                "balance": bal, "top_received": top}


# ---------------------------------------------------------------- проверка по графику

KLINE_HOSTS = ["https://data-api.binance.vision", "https://api.binance.com"]
STABLES = {"USDT", "USDC", "DAI", "BUSD", "FDUSD", "USDE", "TUSD", "USDS", "PYUSD"}


@dataclass
class Candle:
    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


def klines(symbol: str, start: datetime, end: datetime, interval: str = "1m") -> list[Candle]:
    """Минутные свечи с Binance — тот же источник, что графики BINANCE:<пара> в TradingView."""
    symbol = symbol.upper().replace("/", "").replace("BINANCE:", "").strip()
    params = urllib.parse.urlencode({"symbol": symbol, "interval": interval, "limit": 1000,
                                     "startTime": int(start.timestamp() * 1000),
                                     "endTime": int(end.timestamp() * 1000)})
    last_err = None
    for host in [*KLINE_HOSTS, *KLINE_HOSTS]:   # второй круг — после паузы, если сервер просил подождать
        if last_err is not None and getattr(last_err, "code", None) in (418, 429):
            time.sleep(20)
        try:
            req = urllib.request.Request(f"{host}/api/v3/klines?{params}", headers={"User-Agent": "DeclTracker/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                rows = json.loads(r.read().decode())
            return [Candle(datetime.fromtimestamp(k[0] / 1000, tz=timezone.utc), float(k[1]), float(k[2]),
                           float(k[3]), float(k[4]), float(k[5])) for k in rows]
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="ignore")
            if "Invalid symbol" in body:
                raise ApiError(f"Pair {symbol} is not on Binance. Try another one (for example {symbol[:-4] or 'ETH'}USDT) "
                               "or check the chart yourself with Open in TradingView.") from e
            last_err = e
        except (urllib.error.URLError, TimeoutError) as e:
            last_err = e
    raise ApiError(f"Couldn't get candles: {last_err}")


def implied_price(transfers: list[Transfer], token_contract: str = "") -> tuple[float, str] | None:
    """Цена сделки из самой транзакции: сколько стейблкоинов отдали за токен."""
    stable = [t for t in transfers if t.token.upper() in STABLES]
    other = [t for t in transfers if t.token.upper() not in STABLES
             and (not token_contract or t.contract.lower() == token_contract.lower())]
    if not stable or not other:
        return None
    s = max(stable, key=lambda t: t.amount)
    o = max(other, key=lambda t: t.amount)
    if o.amount <= 0:
        return None
    return s.amount / o.amount, o.token


def check_against_chart(candles: list[Candle], when_utc: datetime, price: float | None) -> dict:
    """Сверяет время и цену сделки со свечой той минуты."""
    if not candles:
        return {"ok": None, "text": "No candles for this time."}
    minute = when_utc.replace(second=0, microsecond=0)
    c = next((k for k in candles if k.time == minute), None)
    near = min(candles, key=lambda k: abs((k.time - minute).total_seconds()))
    c = c or near
    lines = [f"Candle {c.time:%Y-%m-%d %H:%M} UTC: low {c.low:g}, high {c.high:g}, close {c.close:g}."]
    if price is None:
        return {"ok": None, "candle": c, "text": " ".join(lines) + " Trade price unknown — only the time was checked."}
    inside = c.low * 0.995 <= price <= c.high * 1.005
    dev = (price - c.close) / c.close * 100
    if inside:
        lines.append(f"Trade price {price:g} is within this minute's range (off the close by {dev:+.2f}%). "
                     "Time and price match the chart.")
    else:
        # где на графике в ±окне была такая цена
        hits = [k for k in candles if k.low <= price <= k.high]
        lines.append(f"Trade price {price:g} is NOT within this minute's range (off by {dev:+.2f}%).")
        if hits:
            best = min(hits, key=lambda k: abs((k.time - minute).total_seconds()))
            lines.append(f"This price was seen at {best.time:%H:%M} UTC — the screenshot time may be in another "
                         "time zone, or this is a different trade.")
        else:
            lines.append("No such price within the window: probably the wrong trade, a different token "
                         "or the DEX price differed from the exchange.")
    return {"ok": inside, "candle": c, "text": " ".join(lines)}


def tradingview_url(symbol: str) -> str:
    s = symbol.upper().replace("/", "")
    if ":" not in s:
        s = "BINANCE:" + s
    return f"https://www.tradingview.com/chart/?symbol={urllib.parse.quote(s)}&interval=1"


# ---------------------------------------------------------------- оценка совпадений

@dataclass
class Match:
    t: Transfer
    amount_diff_pct: float
    time_diff_s: float
    label: str


def rank(transfers: list[Transfer], amount: float | None, when_utc: datetime, window_min: int,
         tolerance_pct: float) -> list[Match]:
    ts = when_utc.timestamp()
    out = []
    for t in transfers:
        ad = abs(t.amount - amount) / amount * 100 if amount else 0.0
        td = t.time.timestamp() - ts
        if amount and ad <= 0.05 and abs(td) <= 120:
            label = "Exact"
        elif (not amount or ad <= max(0.5, tolerance_pct / 2)) and abs(td) <= 600:
            label = "High"
        else:
            label = "Possible"
        out.append(Match(t, ad, td, label))
    w = max(60, window_min * 60)
    out.sort(key=lambda m: (m.amount_diff_pct / max(tolerance_pct, 0.01)) + abs(m.time_diff_s) / w)
    return out


def usd_to_tokens(symbol: str, when_utc: datetime, usd: float) -> tuple[float, float]:
    """Переводит сумму в $ в количество токенов по курсу Binance в ту минуту. Возвращает (кол-во, цена)."""
    sym = symbol.upper()
    if sym in STABLES:
        return usd, 1.0
    from datetime import timedelta
    c = klines(f"{sym}USDT", when_utc - timedelta(minutes=2), when_utc + timedelta(minutes=2))
    if not c:
        raise ApiError(f"No {sym} price for this time — give the amount in tokens.")
    price = min(c, key=lambda k: abs((k.time - when_utc).total_seconds())).close
    return usd / price, price


# ---------------------------------------------------------------- влияние покупки на цену

GECKO = "https://api.geckoterminal.com/api/v2"
GECKO_NET = {1: "eth", 42161: "arbitrum", 137: "polygon_pos", 56: "bsc", 8453: "base", 10: "optimism",
             43114: "avax", 59144: "linea"}
BINANCE_ALIAS = {"WETH": "ETH", "WBTC": "BTC", "WBNB": "BNB", "WPOL": "POL", "WMATIC": "POL", "WAVAX": "AVAX"}


DEXS_NET = {1: "ethereum", 42161: "arbitrum", 137: "polygon", 8453: "base", 10: "optimism", 56: "bsc",
            43114: "avalanche", 59144: "linea"}


def dexscreener_prices(chain_id: int, tokens: list[str]) -> dict[str, tuple[float, float]]:
    """Вторая, независимая цена: DexScreener. {контракт: (цена $, ликвидность $ самого крупного пула)}."""
    net = DEXS_NET.get(chain_id)
    out: dict[str, tuple[float, float]] = {}
    if not net:
        return out
    for i in range(0, len(tokens), 30):
        part = [t.lower() for t in tokens[i:i + 30]]
        try:
            pairs = http_json(f"https://api.dexscreener.com/tokens/v1/{net}/" + ",".join(part), what="DexScreener")
        except ApiError:
            continue
        for pr in pairs if isinstance(pairs, list) else []:
            try:
                base = (pr.get("baseToken") or {}).get("address", "").lower()
                price = float(pr.get("priceUsd") or 0)
                liq = float((pr.get("liquidity") or {}).get("usd") or 0)
            except (TypeError, ValueError, AttributeError):
                continue
            if base in part and price > 0 and liq > out.get(base, (0, -1))[1]:
                out[base] = (price, liq)
        time.sleep(0.3)
    return out


def prices_agree(a: float, b: float, tol: float = 0.05) -> bool:
    return a > 0 and b > 0 and abs(a - b) / min(a, b) <= tol


def _gecko(path: str) -> dict:
    """Бесплатный GeckoTerminal ограничивает частоту (≈30 запросов в минуту) — при отказе ждём и повторяем."""
    req = urllib.request.Request(GECKO + path, headers={"User-Agent": "DeclTracker/1.0", "Accept": "application/json"})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == 5:
                raise
            time.sleep(min(60, 5 * 2 ** attempt))
        except (urllib.error.URLError, TimeoutError):
            if attempt == 5:
                raise
            time.sleep(5)
    raise ApiError("GeckoTerminal is not responding")


def gecko_candles(chain_id: int, token: str, start: datetime, end: datetime, minutes: int) -> tuple[list[Candle], str]:
    """Свечи цены токена на DEX (GeckoTerminal, бесплатно, без ключа) — для токенов, которых нет на Binance."""
    net = GECKO_NET.get(chain_id)
    if not net:
        raise ApiError("No DEX price data for this network.")
    pools = _gecko(f"/networks/{net}/tokens/{token}/pools?page=1").get("data") or []
    if not pools:
        raise ApiError("No DEX liquidity pool found for this token.")
    pool = pools[0]["attributes"]["address"]
    name = pools[0]["attributes"].get("name", "DEX")
    tf, agg = ("minute", minutes) if minutes < 60 else ("hour", minutes // 60)
    limit = min(1000, int((end - start).total_seconds() // (minutes * 60)) + 2)
    q = urllib.parse.urlencode({"aggregate": agg, "before_timestamp": int(end.timestamp()), "limit": limit,
                                "currency": "usd", "token": token})
    rows = _gecko(f"/networks/{net}/pools/{pool}/ohlcv/{tf}?{q}")["data"]["attributes"]["ohlcv_list"]
    out = [Candle(datetime.fromtimestamp(r[0], tz=timezone.utc), float(r[1]), float(r[2]), float(r[3]),
                  float(r[4]), float(r[5])) for r in rows]
    out = sorted([c for c in out if c.time >= start], key=lambda c: c.time)
    return out, f"DEX: {name}"


def _candles_any(sym: str, chain_id: int, contract: str, start: datetime, end: datetime, minutes: int):
    interval = {1: "1m", 15: "15m"}[minutes]
    if sym:
        try:
            pair = f"{BINANCE_ALIAS.get(sym, sym)}USDT"
            return klines(pair, start, end, interval), f"Binance {pair} (as on TradingView)"
        except ApiError:
            pass
    if contract:
        return gecko_candles(chain_id, contract, start, end, minutes)
    raise ApiError("No price data for this token.")


def _close_at(candles: list[Candle], t: datetime) -> float | None:
    before = [c for c in candles if c.time <= t]
    return before[-1].close if before else None


def price_impact(transfers: list[Transfer], buyer: str, chain_id: int, when: datetime,
                 bought: Transfer | None = None) -> dict:
    """Что купили, на сколько $ и как в это время двигалась цена (15-минутные свечи + точки до/после)."""
    buyer = buyer.lower()
    got = [t for t in transfers if t.receiver.lower() == buyer and t.token.upper() not in STABLES]
    others = [t for t in transfers if t.token.upper() not in STABLES]
    stable = [t for t in transfers if t.token.upper() in STABLES]
    stable_usd = None
    if bought is not None and bought.token.upper() in STABLES:
        stable_usd = bought.amount   # купили доллары-стейблы: сумма в $ = количество
        stable = [t for t in transfers if t.token.upper() in STABLES and t.hash == bought.hash] or [bought]
        bought = None
    asset = bought or (got or others or [None])[0]
    if asset is None:
        usd = stable_usd or max((t.amount for t in stable), default=0.0)
        return {"kind": "stable", "usd": usd,
                "text": "Only stablecoins (USDT/USDC) moved in this transaction — their price is always about $1, "
                        "so the buy does not show on a chart."}
    sym = BINANCE_ALIAS.get(asset.token.upper(), asset.token.upper())
    now = datetime.now(timezone.utc)
    c15, source = _candles_any(sym, chain_id, asset.contract, when - timedelta(hours=6),
                               min(now, when + timedelta(hours=6)), 15)
    try:
        c1, _ = _candles_any(sym, chain_id, asset.contract, when - timedelta(minutes=30),
                             min(now, when + timedelta(minutes=75)), 1)
    except ApiError:
        c1 = []
    fine = c1 or c15
    before = _close_at(fine, when - timedelta(minutes=1))
    after15 = _close_at(fine, when + timedelta(minutes=15)) if when + timedelta(minutes=15) <= now else None
    after60 = _close_at(fine, when + timedelta(minutes=60)) if when + timedelta(minutes=60) <= now else None
    win = [c for c in fine if when <= c.time <= when + timedelta(minutes=15)]
    hi = max((c.high for c in win), default=None)
    lo = min((c.low for c in win), default=None)
    sent = [t.amount for t in stable if t.sender.lower() == buyer]
    paid = sum(sent) if sent else max((t.amount for t in stable if t.receiver.lower() != buyer), default=0.0)
    implied = paid / asset.amount if paid and asset.amount else None
    if implied and before and not (0.8 <= implied / before <= 1.25):
        implied, paid = None, 0.0   # стейблы в транзакции не про эту покупку — считаем по рынку
    usd = stable_usd or paid or (asset.amount * before if before else 0.0)
    pct = lambda a, b: (a - b) / b * 100 if a is not None and b else None  # noqa: E731
    bar = next((c for c in c15 if c.time <= when < c.time + timedelta(minutes=15)), None)
    return {"kind": "asset", "symbol": sym, "token": asset.token, "amount": asset.amount, "usd": usd,
            "implied_price": implied, "price_before": before, "after15": after15, "after60": after60,
            "ch15": pct(after15, before), "ch60": pct(after60, before),
            "max_up15": pct(hi, before), "max_down15": pct(lo, before),
            "bar": bar, "bar_change": pct(bar.close, bar.open) if bar else None,
            "candles15": c15, "source": source}


# ---------------------------------------------------------------- любой тикер, включая токенизированные акции
STOCK_NAMES = {"ТЕСЛА": "TSLA", "TESLA": "TSLA", "НВИДИА": "NVDA", "NVIDIA": "NVDA", "ЭППЛ": "AAPL", "APPLE": "AAPL",
               "МАЙКРОСОФТ": "MSFT", "MICROSOFT": "MSFT", "АМАЗОН": "AMZN", "AMAZON": "AMZN", "ГУГЛ": "GOOGL",
               "GOOGLE": "GOOGL", "МЕТА": "META", "КОИНБЕЙС": "COIN", "COINBASE": "COIN", "MICROSTRATEGY": "MSTR",
               "НЕТФЛИКС": "NFLX", "NETFLIX": "NFLX", "ПАЛАНТИР": "PLTR", "PALANTIR": "PLTR", "AMD": "AMD"}
COIN_NAMES = {"БИТКОИН": "BTC", "BITCOIN": "BTC", "ЭФИР": "ETH", "ЭФИРИУМ": "ETH", "ETHEREUM": "ETH",
              "ПЕПЕ": "PEPE", "ШИБА": "SHIB", "ТЕЗЕР": "USDT"}
GECKO_FREE_NETS = [(1, "eth"), (42161, "arbitrum"), (137, "polygon_pos"), (8453, "base"), (10, "optimism")]


@dataclass
class TokenInfo:
    chain_id: int
    contract: str
    symbol: str
    name: str
    is_stock: bool = False
    binance: str = ""          # пара на Binance для графика, если есть
    volume24: float = 0.0


def _is_stock_token(symbol: str, name: str) -> bool:
    """Токенизированная акция — только по названию эмитента (Ondo, xStocks, Dinari, Backed), не по окончанию тикера."""
    n = name.lower()
    return any(k in n for k in ("tokenized", "xstock", "dinari", "backed", "ondo"))


def resolve_token(ticker: str, chain_hint: int | None = None) -> list[TokenInfo]:
    """Ищет контракт токена по тикеру. Для акций (TSLA, NVDA…) — их токенизированные версии (TSLAon, TSLAx)."""
    t = ticker.strip().upper()
    t = STOCK_NAMES.get(t, COIN_NAMES.get(t, t))
    out: list[TokenInfo] = []
    for cid, toks in TOKENS.items():
        if chain_hint and cid != chain_hint:
            continue
        for label, addr in toks.items():
            if token_symbol(label).upper() == t or label.split()[0].upper() == t:
                sym = BINANCE_ALIAS.get(label.split()[0].upper(), token_symbol(label).upper())
                out.append(TokenInfo(cid, addr, label.split()[0], label, False, sym))
    if out:
        return sorted(out, key=lambda x: [c.id for c in CHAINS].index(x.chain_id))
    variants = {t, t + "ON", t + "X", t + ".D"}
    found: dict[tuple, TokenInfo] = {}
    for cid, net in GECKO_FREE_NETS:
        if chain_hint and cid != chain_hint:
            continue
        try:
            d = _gecko(f"/search/pools?query={urllib.parse.quote(t)}&network={net}&include=base_token,quote_token&page=1")
        except (urllib.error.URLError, OSError, ValueError):
            continue
        toks = {x["id"]: x["attributes"] for x in d.get("included", [])}
        for pool in d.get("data", []):
            vol = float((pool["attributes"].get("volume_usd") or {}).get("h24") or 0)
            for side in ("base_token", "quote_token"):
                a = toks.get(pool["relationships"][side]["data"]["id"])
                if not a or a.get("symbol", "").upper() not in variants:
                    continue
                k = (cid, a["address"].lower())
                info = found.setdefault(k, TokenInfo(cid, a["address"].lower(), a["symbol"], a.get("name", ""),
                                                     _is_stock_token(a["symbol"], a.get("name", ""))))
                info.volume24 += vol
    return sorted(found.values(), key=lambda x: -x.volume24)
