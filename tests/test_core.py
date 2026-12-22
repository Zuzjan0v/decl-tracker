"""Проверки без интернета: разбор деклараций, разбор крипто-скриншота, сверка с графиком, база."""
import sys, tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tracker import bonds, crypto
from tracker.db import DB

def test_bond_rows():
    t = bonds.parse_row_text("14 BONHAM TX INDPT SCH DIST BLDG 2023 B/E PSF GTD 5.00 % Du0 Feb 15.2027 purchaso 8/4/2026 YesS100.001-S250.000")
    assert t.row_no == "14" and t.tx_type == "purchase" and t.tx_date == "2026-08-04"
    assert (t.amount_min, t.amount_max) == (100001, 250000) and t.notified == "Yes"
    assert t.state == "TX" and t.coupon == 5.0 and t.maturity == "2027-02-15"
    # "SALES TAX" в названии не путается с типом сделки
    t = bonds.parse_row_text("9 DALLAS TX AREA RAPID TRAN SALES TAX REV B/E 5.00 % Due Dec 1, 2026 sale 8/4/2026 No $1,001 - $15,000")
    assert t.tx_type == "sale" and t.issuer.startswith("DALLAS") and t.amount_max == 15000
    # формат Конгресса: владелец SP, две даты, сумма
    t = bonds.parse_row_text("SP Apple Inc. (AAPL) P 01/02/2026 01/20/2026 $15,001 - $50,000")
    assert t is None  # нет слова purchase — "P" в Конгрессе не распознаём как сделку без контекста
    t = bonds.parse_row_text("SP NVIDIA Corp purchase 01/02/2026 01/20/2026 Over $50,000,000")
    assert t.owner == "SP" and t.amount_min == 50000001 and t.amount_max is None
    assert bonds.parse_row_text("Transaction Type Date Amount") is None

def test_filer_from_filename():
    assert bonds.guess_filer([], "Donald-J-Trump-09.8.2026-278T.pdf") == "Donald J Trump"

def test_crypto_fields():
    text = ("Swap 1,250.5 PEPE for 3,000 USDT  Txn Hash 0x" + "a" * 64 +
            " From 0x" + "B" * 40 + " 2026-08-04 14:23:11 UTC  $3,000.00")
    f = crypto.extract_fields(text)
    assert f["hashes"] == ["0x" + "a" * 64]
    assert f["addresses"] == ["0x" + "b" * 40]
    assert (1250.5, "PEPE") in f["amounts"] and f["datetimes"][0] == datetime(2026, 8, 4, 14, 23, 11)
    assert f["usd"] == [3000.0]
    # OCR спутал 0 и O в хеше
    f = crypto.extract_fields("0x" + "O1" * 32)
    assert f["hashes"] == ["0x" + "01" * 32]

def test_implied_price_and_chart():
    T = lambda tok, amt: crypto.Transfer(datetime.now(timezone.utc), 1, "0x1", "0xa", "0xb", tok, "", "0xc", amt)
    p, tok = crypto.implied_price([T("USDC", 3000.0), T("WETH", 1.0)])
    assert p == 3000.0 and tok == "WETH"
    t0 = datetime(2026, 8, 4, 14, 20, tzinfo=timezone.utc)
    candles = [crypto.Candle(t0 + timedelta(minutes=i), 100 + i, 101 + i, 99 + i, 100.5 + i, 1) for i in range(10)]
    assert crypto.check_against_chart(candles, t0 + timedelta(minutes=3, seconds=40), 102.5)["ok"] is True
    v = crypto.check_against_chart(candles, t0 + timedelta(minutes=3), 107.5)
    assert v["ok"] is False and "14:27" in v["text"]

def test_db_dedupe():
    d = DB(Path(tempfile.mkdtemp()) / "t.db")
    row = bonds.parse_row_text("7 X CNTY TX B/E 5.00 % Due Jul 1, 2027 purchase 8/4/2026 Yes $100,001 - $250,000").as_dict()
    assert d.add_report("A", "s", [row]) == (1, 0)
    assert d.add_report("A", "s", [row]) == (0, 1)
    assert len(d.search_bonds(text="CNTY", state="TX")) == 1

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); print("ok", name)
