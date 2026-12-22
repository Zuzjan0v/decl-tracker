"""Разбор таблиц сделок из деклараций (OGE 278-T, House/Senate PTR и похожие)."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .ocr import Page, Word, group_rows

TYPE_RE = re.compile(
    r"(?<![A-Za-z])(purchas[a-z]?|sale\s*\(\s*partial\s*\)|sale\s*\(\s*full\s*\)|sal[eo]|exchang[a-z]?)(?![A-Za-z])",
    re.I,
)
DATE_RE = re.compile(r"(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4}|\d{2})(?!\d)")
NOTIF_RE = re.compile(r"(?<![A-Za-z])(Yes|Yos|Ye5|No|N0)(?![a-z])")
NUM = r"\d{1,3}(?:,\d{3})+|\d+"
RANGE_RE = re.compile(rf"\$\s*({NUM})\s*[-–—~]+\s*\$\s*({NUM})")
OVER_RE = re.compile(rf"(?:Over|More\s+than)\s*\$\s*({NUM})", re.I)
NONE_RE = re.compile(r"None\s*\(or\s*less\s*than\s*\$\s*1,?000\)", re.I)
COUPON_RE = re.compile(r"(\d{1,2}\.\d{1,4})\s*%")
DUE_RE = re.compile(r"Du[eo0]\s*([A-Za-z]{3})[a-z]*\.?\s*(\d{1,2})\s*[,.]?\s*(\d{4})", re.I)
OWNER_CODES = {"SP", "JT", "DC", "SELF", "SPOUSE", "JOINT", "CHILD", "DEPENDENT"}

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

STATE_NAMES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA",
    "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE", "FLORIDA": "FL", "GEORGIA": "GA",
    "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS",
    "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA",
    "MICHIGAN": "MI", "MINNESOTA": "MN", "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT",
    "NEBRASKA": "NE", "NEVADA": "NV", "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM",
    "NEW YORK": "NY", "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK",
    "OREGON": "OR", "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC",
    "SOUTH DAKOTA": "SD", "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT",
    "VIRGINIA": "VA", "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
    "PUERTO RICO": "PR", "DISTRICT OF COLUMBIA": "DC",
}
STATE_CODES = set(STATE_NAMES.values())
# Коды, которые часто встречаются как обычные слова/сокращения в названиях облигаций
AMBIGUOUS_CODES = {"OR", "ME", "OH", "HI", "ID", "DE", "LA", "MA", "PA", "IN", "CO", "DC"}


@dataclass
class BondTx:
    row_no: str = ""
    owner: str = ""
    asset: str = ""
    issuer: str = ""
    state: str = ""
    coupon: float | None = None
    maturity: str = ""
    tx_type: str = ""
    tx_date: str = ""
    notified: str = ""
    amount_text: str = ""
    amount_min: int | None = None
    amount_max: int | None = None
    raw: str = field(default="", repr=False)

    def as_dict(self) -> dict:
        return asdict(self)


def _iso(m: re.Match) -> str:
    mo, d, y = int(m.group(1)), int(m.group(2)), m.group(3)
    yy = int(y) + 2000 if len(y) == 2 else int(y)
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return ""
    return f"{yy:04d}-{mo:02d}-{d:02d}"


def _num(s: str) -> int:
    return int(s.replace(",", ""))


def normalize_amount_text(s: str) -> str:
    s = re.sub(r"[S§]\s*(?=\d)", "$", s)          # S100,001 -> $100,001
    s = re.sub(r"(?<=\d)\.(?=\d{3}(?!\d))", ",", s)  # 100.001 -> 100,001
    s = re.sub(r"(?<=\d)[Oo](?=[\d,])", "0", s)
    return s


def parse_amount(s: str) -> tuple[str, int | None, int | None]:
    s = normalize_amount_text(s)
    m = RANGE_RE.search(s)
    if m:
        lo, hi = _num(m.group(1)), _num(m.group(2))
        return f"${lo:,} - ${hi:,}", lo, hi
    m = OVER_RE.search(s)
    if m:
        lo = _num(m.group(1))
        return f"Over ${lo:,}", lo + 1, None
    if NONE_RE.search(s):
        return "Less than $1,000", 0, 1000
    return "", None, None


def normalize_type(t: str) -> str:
    t = t.lower()
    if t.startswith("purchas"):
        return "purchase"
    if "partial" in t:
        return "sale (partial)"
    if t.startswith("sal"):
        return "sale"
    if t.startswith("exchang"):
        return "exchange"
    return t


def guess_state(issuer: str) -> str:
    up = f" {issuer.upper()} "
    for name, code in sorted(STATE_NAMES.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"(?<![A-Z]){re.escape(name)}(?![A-Z])", up):
            # "WASHINGTON" бывает округом, но в большинстве случаев это штат
            return code
    tokens = re.findall(r"[A-Z]{2,}", up)
    for i, tok in enumerate(tokens):
        if tok in STATE_CODES and (tok not in AMBIGUOUS_CODES or i > 0):
            return tok
    return ""


def parse_asset(asset: str) -> dict:
    out = {"issuer": "", "coupon": None, "maturity": "", "state": ""}
    m = COUPON_RE.search(asset)
    if m:
        try:
            out["coupon"] = float(m.group(1))
        except ValueError:
            pass
    m = DUE_RE.search(asset)
    if m:
        mon = MONTHS.get(m.group(1).lower()[:3])
        if mon:
            out["maturity"] = f"{int(m.group(3)):04d}-{mon:02d}-{int(m.group(2)):02d}"
    cut = len(asset)
    for pat in (r"\sB/E\b", r"\sOID\b", r"\s\d{1,2}\.\d{1,4}\s*%", r"\sDu[eo0]\s"):
        mm = re.search(pat, asset, re.I)
        if mm:
            cut = min(cut, mm.start())
    out["issuer"] = asset[:cut].strip(" ,;-")
    out["state"] = guess_state(out["issuer"] or asset)
    return out


def parse_row_text(text: str) -> BondTx | None:
    """Разбирает одну строку таблицы. Возвращает None, если это не сделка."""
    t = " ".join(text.split())
    # тип сделки — то слово, сразу за которым идёт дата (так "SALES TAX" в названии не мешает)
    tm = dm = None
    for cand in TYPE_RE.finditer(t):
        d = DATE_RE.search(t[cand.end():])
        if d and d.start() <= 40:
            tm, dm = cand, d
            break
    if not tm:
        return None
    after = t[tm.end():]
    before = t[: tm.start()].strip(" |")
    tx = BondTx(raw=t)
    tx.tx_type = normalize_type(tm.group(1))
    tx.tx_date = _iso(dm)

    # номер строки и владелец (SP/JT/DC) в начале
    m = re.match(r"^(\d{1,4})[.)]?\s+", before)
    if m:
        tx.row_no = m.group(1)
        before = before[m.end():]
    first = before.split(" ", 1)[0].upper().strip(":")
    if first in OWNER_CODES:
        tx.owner = first
        before = before.split(" ", 1)[1] if " " in before else ""
    tx.asset = before.strip()

    rest = after[dm.end():]
    nm = NOTIF_RE.search(rest[:20])
    if nm:
        tx.notified = "Yes" if nm.group(1).lower().startswith("y") else "No"
    tx.amount_text, tx.amount_min, tx.amount_max = parse_amount(rest)
    if not tx.amount_text:
        # в формах Конгресса сумма бывает до даты уведомления
        tx.amount_text, tx.amount_min, tx.amount_max = parse_amount(after)
    info = parse_asset(tx.asset)
    tx.issuer, tx.coupon, tx.maturity, tx.state = info["issuer"], info["coupon"], info["maturity"], info["state"]
    return tx if tx.asset else None


def parse_pages(pages: list[Page]) -> tuple[list[BondTx], list[str]]:
    """Возвращает (сделки, строки которые похожи на сделки, но не разобрались)."""
    txs: list[BondTx] = []
    unparsed: list[str] = []
    for page in pages:
        last: BondTx | None = None
        last_cols: tuple[float, float] | None = None
        for row in group_rows(page.words):
            text = " ".join(w.text for w in row)
            tx = parse_row_text(text)
            if tx:
                txs.append(tx)
                last = tx
                last_cols = _asset_columns(row)
                continue
            # перенос длинного названия облигации на следующую строку
            if last and last_cols and _is_continuation(row, last_cols):
                last.asset = f"{last.asset} {text}".strip()
                info = parse_asset(last.asset)
                last.issuer, last.coupon, last.maturity, last.state = (
                    info["issuer"], info["coupon"], info["maturity"], info["state"])
                continue
            last = None
            if DATE_RE.search(text) and "$" in normalize_amount_text(text):
                unparsed.append(text)
    return txs, unparsed


def _asset_columns(row: list[Word]) -> tuple[float, float] | None:
    type_word = next((w for w in row if TYPE_RE.search(w.text)), None)
    if not type_word:
        return None
    asset_words = [w for w in row if w.x1 <= type_word.x0 and not re.fullmatch(r"\d{1,4}", w.text)]
    if not asset_words:
        return None
    return min(w.x0 for w in asset_words), type_word.x0


def _is_continuation(row: list[Word], cols: tuple[float, float]) -> bool:
    lo, hi = cols
    tol = 15
    return all(w.x0 >= lo - tol and w.x1 <= hi + tol for w in row) and not DATE_RE.search(
        " ".join(w.text for w in row))


FILER_RE = re.compile(
    r"(?:Filer'?s?\s*(?:Name|Information)|Name\s+of\s+(?:Filer|Reporting\s+Individual)|Full\s+Name)\s*[:\-]?\s*"
    r"([A-Z][A-Za-z.'\-]+(?:,?\s+[A-Z][A-Za-z.'\-]+){1,4})")


def guess_filer(pages: list[Page], path: str) -> str:
    for p in pages[:2]:
        m = FILER_RE.search(" ".join(p.text().split()))
        if m:
            return m.group(1).strip(" ,")
    stem = Path(path).stem
    stem = re.sub(r"[-_ .]*\d[\d.\-_ ]*.*$", "", stem)  # отрезаем даты и номер формы
    stem = re.sub(r"(278T?|PTR|ANNUAL)$", "", stem, flags=re.I)
    words = [w for w in re.split(r"[-_ ,]+", stem) if w]
    if 2 <= len(words) <= 5 and all(re.fullmatch(r"[A-Za-z.']+", w) for w in words):
        return " ".join(w.capitalize() if len(w) > 1 else w.upper() for w in words)
    return ""
