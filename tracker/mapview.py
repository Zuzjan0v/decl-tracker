"""Карта денег: кружки — кошельки, биржи, сделки, монеты; стрелки — кто кому что передал.

Строится из уже проверенных результатов (сделка, владелец, держит, крупные покупатели). Щелчок по кошельку
раскрывает его дальше; колесо — масштаб, перетаскивание — сдвиг.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsItem, QGraphicsObject, QGraphicsScene, QGraphicsView

from . import theme

W, H = 168, 50
KIND = {   # цвет рамки, подпись типа
    "tx": (theme.ACCENT, "trade"),
    "wallet": (theme.INFO, "wallet"),
    "contract": ("#b48cff", "contract"),
    "exchange": (theme.MUTED, "exchange"),
    "token": (theme.ACCENT, "coin"),
    "pool": ("#b48cff", "pool"),
    "btc": ("#f7931a", "bitcoin"),
}
EDGE = {"buy": theme.GOOD, "sell": theme.BAD, "fund": theme.MUTED, "link": theme.INFO, "hold": theme.FAINT}


@dataclass
class NodeData:
    id: str
    title: str
    kind: str
    sub: str = ""
    chain_id: int | None = None
    root: bool = False
    extra: dict = field(default_factory=dict)


class NodeItem(QGraphicsObject):
    def __init__(self, d: NodeData, view: "MoneyMap"):
        super().__init__()
        self.d, self.view = d, view
        self.edges: list[EdgeItem] = []
        self.loaded = False
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setZValue(2)
        self.hover = False
        self.setToolTip(f"{d.title}\n{d.sub}\n{d.id}" if d.id.startswith("0x") else f"{d.title}\n{d.sub}")

    def boundingRect(self) -> QRectF:
        return QRectF(-W / 2 - 3, -H / 2 - 3, W + 6, H + 6)

    def paint(self, p: QPainter, *_):
        col, kind_name = KIND.get(self.d.kind, (theme.MUTED, ""))
        r = QRectF(-W / 2, -H / 2, W, H)
        sel = self.isSelected()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QBrush(QColor(theme.CARD2 if (self.hover or sel) else theme.CARD)))
        p.setPen(QPen(QColor(col), 2.4 if (sel or self.d.root) else 1.3))
        p.drawRoundedRect(r, 9, 9)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(col)))
        p.drawEllipse(QPointF(-W / 2 + 13, -H / 2 + 15), 4, 4)
        f = QFont(self.view.font())
        f.setPointSizeF(8.5)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(theme.TEXT))
        fm = p.fontMetrics()
        p.drawText(QRectF(-W / 2 + 23, -H / 2 + 5, W - 30, 20), Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(self.d.title, Qt.TextElideMode.ElideMiddle, W - 30))
        f.setBold(False)
        f.setPointSizeF(7.8)
        p.setFont(f)
        p.setPen(QColor(theme.MUTED))
        sub = self.d.sub or kind_name
        p.drawText(QRectF(-W / 2 + 12, -H / 2 + 25, W - 20, 20), Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(sub, Qt.TextElideMode.ElideRight, W - 20))
        if self.d.kind in ("wallet", "contract") and not self.loaded:
            p.setPen(QColor(theme.ACCENT))
            p.drawText(QRectF(W / 2 - 20, -H / 2 + 5, 14, 20), Qt.AlignmentFlag.AlignCenter, "+")

    def hoverEnterEvent(self, e):
        self.hover = True
        self.update()

    def hoverLeaveEvent(self, e):
        self.hover = False
        self.update()

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            for e in self.edges:
                e.adjust()
        return super().itemChange(change, value)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if (e.screenPos() - e.buttonDownScreenPos(Qt.MouseButton.LeftButton)).manhattanLength() < 4:
            self.view.clicked.emit(self.d)


class EdgeItem(QGraphicsItem):
    def __init__(self, a: NodeItem, b: NodeItem, text: str, kind: str):
        super().__init__()
        self.a, self.b, self.text, self.kind = a, b, text, kind
        self.setZValue(1)
        a.edges.append(self)
        b.edges.append(self)
        self.p1 = self.p2 = QPointF()
        self.adjust()

    def _clip(self, c: QPointF, other: QPointF) -> QPointF:
        """Точка на рамке прямоугольника узла в сторону другого узла."""
        dx, dy = other.x() - c.x(), other.y() - c.y()
        if dx == 0 and dy == 0:
            return c
        sx = (W / 2 + 4) / abs(dx) if dx else math.inf
        sy = (H / 2 + 4) / abs(dy) if dy else math.inf
        s = min(sx, sy, 1.0)
        return QPointF(c.x() + dx * s, c.y() + dy * s)

    def adjust(self):
        self.prepareGeometryChange()
        a, b = self.a.pos(), self.b.pos()
        self.p1, self.p2 = self._clip(a, b), self._clip(b, a)

    def boundingRect(self) -> QRectF:
        return QRectF(self.p1, self.p2).normalized().adjusted(-90, -20, 90, 20)

    def paint(self, p: QPainter, *_):
        col = QColor(EDGE.get(self.kind, theme.MUTED))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(col, 1.4)
        if self.kind in ("hold", "link"):
            pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.drawLine(self.p1, self.p2)
        ang = math.atan2(self.p2.y() - self.p1.y(), self.p2.x() - self.p1.x())
        tip = self.p2
        a1 = QPointF(tip.x() - 9 * math.cos(ang - 0.4), tip.y() - 9 * math.sin(ang - 0.4))
        a2 = QPointF(tip.x() - 9 * math.cos(ang + 0.4), tip.y() - 9 * math.sin(ang + 0.4))
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([tip, a1, a2]))
        if self.text:
            mid = QPointF((self.p1.x() + self.p2.x()) / 2, (self.p1.y() + self.p2.y()) / 2)
            f = QFont()
            f.setPointSizeF(7.6)
            p.setFont(f)
            fm = p.fontMetrics()
            t = fm.elidedText(self.text, Qt.TextElideMode.ElideRight, 150)
            w = fm.horizontalAdvance(t) + 10
            box = QRectF(mid.x() - w / 2, mid.y() - 9, w, 18)
            path = QPainterPath()
            path.addRoundedRect(box, 5, 5)
            p.fillPath(path, QColor(theme.BG))
            p.setPen(col)
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, t)


class MoneyMap(QGraphicsView):
    clicked = Signal(object)        # NodeData

    def __init__(self):
        super().__init__()
        self.sc = QGraphicsScene(self)
        self.setScene(self.sc)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QColor(theme.BG))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nodes: dict[str, NodeItem] = {}
        self.edge_keys: set = set()
        self.sc.setSceneRect(-4000, -4000, 8000, 8000)

    # ---------- данные
    def clear(self):
        self.sc.clear()
        self.nodes.clear()
        self.edge_keys.clear()

    def node(self, d: NodeData, near: str | None = None) -> NodeItem:
        key = d.id.lower()
        n = self.nodes.get(key)
        if n:
            if d.sub and (not n.d.sub or d.root):
                n.d.sub = d.sub
            if d.kind != n.d.kind and n.d.kind == "wallet":
                n.d.kind = d.kind                        # уточнили: это контракт/биржа
            if d.title and not d.title.startswith("0x") and n.d.title.startswith("0x"):
                n.d.title = d.title
            n.d.root = n.d.root or d.root
            n.update()
            return n
        n = NodeItem(d, self)
        base = self.nodes.get(near.lower()).pos() if near and near.lower() in self.nodes else QPointF(0, 0)
        if not self.nodes:
            n.setPos(0, 0)
        else:
            ang = random.uniform(0, 2 * math.pi)
            n.setPos(base + QPointF(260 * math.cos(ang), 170 * math.sin(ang)))
        self.sc.addItem(n)
        self.nodes[key] = n
        return n

    def edge(self, a: str, b: str, text: str = "", kind: str = "fund"):
        a, b = a.lower(), b.lower()
        if a not in self.nodes or b not in self.nodes or a == b or (a, b, text) in self.edge_keys:
            return
        self.edge_keys.add((a, b, text))
        self.sc.addItem(EdgeItem(self.nodes[a], self.nodes[b], text, kind))

    def mark_loaded(self, key: str):
        n = self.nodes.get(key.lower())
        if n:
            n.loaded = True
            n.update()

    # ---------- раскладка: пружины между связанными, отталкивание между всеми
    def relax(self, steps: int = 140, fit: bool = True):
        items = list(self.nodes.values())
        if len(items) < 2:
            if fit:
                self.fit()
            return
        pos = {n: [n.pos().x(), n.pos().y()] for n in items}
        links = {(e.a, e.b) for n in items for e in n.edges}
        k = 230.0
        for s in range(steps):
            t = 40.0 * (1 - s / steps) + 2
            disp = {n: [0.0, 0.0] for n in items}
            for i, u in enumerate(items):
                for v in items[i + 1:]:
                    dx, dy = pos[u][0] - pos[v][0], (pos[u][1] - pos[v][1]) * 1.6
                    d2 = dx * dx + dy * dy + 0.01
                    f = k * k / d2
                    disp[u][0] += dx * f
                    disp[u][1] += dy * f
                    disp[v][0] -= dx * f
                    disp[v][1] -= dy * f
            for u, v in links:
                dx, dy = pos[u][0] - pos[v][0], pos[u][1] - pos[v][1]
                d = math.hypot(dx, dy) + 0.01
                f = d * d / k / d
                disp[u][0] -= dx * f
                disp[u][1] -= dy * f
                disp[v][0] += dx * f
                disp[v][1] += dy * f
            for n in items:
                if n.d.root:
                    continue
                dx, dy = disp[n]
                d = math.hypot(dx, dy) + 0.01
                pos[n][0] += dx / d * min(d, t)
                pos[n][1] += dy / d * min(d, t)
        for n in items:
            n.setPos(pos[n][0], pos[n][1])
        if fit:
            self.fit()

    def fit(self):
        if not self.nodes:
            return
        r = QRectF()
        for n in self.nodes.values():
            r = r.united(n.sceneBoundingRect())
        r = r.adjusted(-60, -60, 60, 60)
        self.fitInView(r, Qt.AspectRatioMode.KeepAspectRatio)
        s = self.transform().m11()
        if s > 1.15 or s < 0.72:       # не раздуваем 2–3 узла и не мельчим большую карту — дальше колесом
            self.resetTransform()
            if s < 0.72:
                self.scale(0.72, 0.72)
            self.centerOn(r.center())

    def select(self, key: str):
        n = self.nodes.get(key.lower())
        if n:
            self.sc.clearSelection()
            n.setSelected(True)
            if not self.mapFromScene(n.pos()).y() in range(0, self.viewport().height()) or \
                    not self.mapFromScene(n.pos()).x() in range(0, self.viewport().width()):
                self.centerOn(n)

    def wheelEvent(self, e):
        f = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
        s = self.transform().m11() * f
        if 0.25 <= s <= 2.5:
            self.scale(f, f)

    def drawForeground(self, p: QPainter, rect: QRectF):
        if self.nodes:
            return
        p.resetTransform()
        p.setPen(QColor(theme.FAINT))
        f = QFont(self.font())
        f.setPointSizeF(10.5)
        p.setFont(f)
        p.drawText(self.viewport().rect().adjusted(40, 0, -40, 0), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                   "The money map will appear here.\nDrop a screenshot or paste a hash or address into the bar above — "
                   "the app shows who bought, where their money came from and who they're linked to.\n"
                   "Click a wallet to expand it.")
