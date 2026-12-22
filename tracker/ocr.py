"""Локальное распознавание текста (без интернета): картинки и PDF -> слова с координатами."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}

_engine = None


@dataclass
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def h(self) -> float:
        return max(1.0, self.y1 - self.y0)


@dataclass
class Page:
    source: str
    number: int
    words: list[Word]

    def text(self) -> str:
        return "\n".join(" ".join(w.text for w in row) for row in group_rows(self.words))


def _model_dir() -> Path | None:
    # В собранном .exe модели лежат рядом с программой (PyInstaller кладёт их в _MEIPASS).
    base = getattr(sys, "_MEIPASS", None)
    if base:
        p = Path(base) / "rapidocr" / "models"
        if p.exists():
            return p
    return None


def engine():
    global _engine
    if _engine is None:
        from rapidocr import LangRec, RapidOCR

        params = {"Rec.lang_type": LangRec.EN, "Global.log_level": "error"}
        md = _model_dir()
        if md:
            params["Global.model_root_dir"] = str(md)
        _engine = RapidOCR(params=params)
    return _engine


def ocr_array(img_bgr: np.ndarray) -> list[Word]:
    res = engine()(img_bgr)
    words: list[Word] = []
    if res is None or res.boxes is None:
        return words
    for box, txt in zip(res.boxes, res.txts):
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        t = str(txt).strip()
        if t:
            words.append(Word(min(xs), min(ys), max(xs), max(ys), t))
    return words


def _load_image(path: str) -> np.ndarray:
    # cv2.imread не открывает пути с кириллицей, поэтому читаем байты сами
    from PIL import Image

    with Image.open(path) as im:
        im = im.convert("RGB")
        arr = np.asarray(im)
    return np.ascontiguousarray(arr[:, :, ::-1])


def _pdf_pages(path: str, progress=None) -> list[Page]:
    import fitz  # PyMuPDF

    pages: list[Page] = []
    with fitz.open(path) as doc:
        total = doc.page_count
        for i, page in enumerate(doc):
            if progress:
                progress(i, total, f"{os.path.basename(path)}: страница {i + 1} из {total}")
            raw = page.get_text("words")
            if len(raw) > 20:
                # В PDF уже есть текстовый слой — берём его, это точнее OCR
                words = [Word(w[0], w[1], w[2], w[3], w[4]) for w in raw]
                # склеиваем слова одной ячейки не нужно: парсер работает по строкам
            else:
                pix = page.get_pixmap(matrix=fitz.Matrix(2.2, 2.2), alpha=False)
                arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                arr = np.ascontiguousarray(arr[:, :, :3][:, :, ::-1])
                words = ocr_array(arr)
            pages.append(Page(path, i + 1, words))
    return pages


def read_file(path: str, progress=None) -> list[Page]:
    ext = Path(path).suffix.lower()
    if ext == ".pdf":
        return _pdf_pages(path, progress)
    if ext in IMAGE_EXT:
        if progress:
            progress(0, 1, f"{os.path.basename(path)}: распознавание")
        return [Page(path, 1, ocr_array(_load_image(path)))]
    raise ValueError(f"Неподдерживаемый формат: {ext}")


def group_rows(words: list[Word]) -> list[list[Word]]:
    """Группирует слова в строки таблицы по вертикали, внутри строки — слева направо."""
    if not words:
        return []
    ws = sorted(words, key=lambda w: w.yc)
    med_h = float(np.median([w.h for w in ws]))
    rows: list[list[Word]] = []
    centers: list[float] = []
    for w in ws:
        if rows and abs(w.yc - centers[-1]) <= med_h * 0.55:
            rows[-1].append(w)
            centers[-1] = sum(x.yc for x in rows[-1]) / len(rows[-1])
        else:
            rows.append([w])
            centers.append(w.yc)
    return [sorted(r, key=lambda w: w.x0) for r in rows]
