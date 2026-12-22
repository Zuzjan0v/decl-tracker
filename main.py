import sys


def selftest(image: str, out: str) -> None:
    """Проверка собранной программы без окна: распознать скриншот и записать результат."""
    from tracker import bonds, ocr
    txs, _ = bonds.parse_pages(ocr.read_file(image))
    with open(out, "w", encoding="utf-8") as f:
        for t in txs:
            f.write(f"{t.row_no}|{t.issuer}|{t.tx_type}|{t.tx_date}|{t.amount_text}\n")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--selftest":
        selftest(sys.argv[2], sys.argv[3])
    else:
        from tracker.app import main
        main()
