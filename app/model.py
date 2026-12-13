"""Vector object model: VectorItem + (de)serialization helpers. Scene units are millimetres."""
import math
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QPainterPath, QPen, QBrush, QColor, QTransform
from PySide6.QtWidgets import QGraphicsPathItem, QGraphicsItem, QStyle

ET = QPainterPath.ElementType


def path_to_list(path: QPainterPath):
    out = []
    i, n = 0, path.elementCount()
    while i < n:
        e = path.elementAt(i)
        if e.type == ET.MoveToElement:
            out.append(["M", e.x, e.y]); i += 1
        elif e.type == ET.LineToElement:
            out.append(["L", e.x, e.y]); i += 1
        elif e.type == ET.CurveToElement and i + 2 < n:
            c2 = path.elementAt(i + 1); ep = path.elementAt(i + 2)
            out.append(["C", e.x, e.y, c2.x, c2.y, ep.x, ep.y]); i += 3
        else:
            i += 1
    return out


def list_to_path(lst) -> QPainterPath:
    p = QPainterPath()
    for el in lst:
        if el[0] == "M":
            p.moveTo(el[1], el[2])
        elif el[0] == "L":
            p.lineTo(el[1], el[2])
        elif el[0] == "C":
            p.cubicTo(el[1], el[2], el[3], el[4], el[5], el[6])
    return p


def split_subpaths(path: QPainterPath):
    """Split a path into its subpaths, keeping curves."""
    parts, cur = [], None
    for el in path_to_list(path):
        if el[0] == "M":
            if cur is not None and cur.elementCount() > 1:
                parts.append(cur)
            cur = QPainterPath(); cur.moveTo(el[1], el[2])
        elif cur is not None:
            if el[0] == "L":
                cur.lineTo(el[1], el[2])
            else:
                cur.cubicTo(*el[1:])
    if cur is not None and cur.elementCount() > 1:
        parts.append(cur)
    return parts


def path_is_closed(path: QPainterPath, eps=0.01) -> bool:
    subs = split_subpaths(path)
    if not subs:
        return False
    for s in subs:
        a = s.elementAt(0); b = s.elementAt(s.elementCount() - 1)
        if abs(a.x - b.x) > eps or abs(a.y - b.y) > eps:
            return False
    return True


def transform_to_list(t: QTransform):
    return [t.m11(), t.m12(), t.m13(), t.m21(), t.m22(), t.m23(), t.m31(), t.m32(), t.m33()]


def list_to_transform(v) -> QTransform:
    return QTransform(*v)


class VectorItem(QGraphicsPathItem):
    KIND_NAMES = {
        "path": "צורה", "line": "קו", "polyline": "קו שבור", "rect": "מלבן",
        "ellipse": "אליפסה", "polygon": "מצולע", "text": "טקסט",
    }
    _counter = 0
    show_fill = True

    def __init__(self, path=None, kind="path", meta=None, name=None):
        super().__init__(path if path is not None else QPainterPath())
        self.kind = kind
        self.meta = dict(meta or {})
        self.locked = False
        VectorItem._counter += 1
        self.name = name or f"{self.KIND_NAMES.get(kind, 'צורה')} {VectorItem._counter}"
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable |
                      QGraphicsItem.ItemSendsGeometryChanges)
        pen = QPen(QColor("#202020"), 0)
        pen.setCosmetic(True)
        self.setPen(pen)
        self._update_closed()

    # -- geometry -------------------------------------------------
    def setPath(self, path):
        super().setPath(path)
        self._update_closed()

    def _update_closed(self):
        self.closed = self.kind in ("rect", "ellipse", "polygon", "text") or path_is_closed(self.path())

    def scene_path(self) -> QPainterPath:
        return self.sceneTransform().map(self.path())

    def set_locked(self, v):
        self.locked = bool(v)
        self.setFlag(QGraphicsItem.ItemIsMovable, not self.locked)

    # -- painting -------------------------------------------------
    def paint(self, painter, option, widget=None):
        sel = bool(option.state & QStyle.State_Selected)
        if self.show_fill and self.closed:
            painter.setBrush(QBrush(QColor(60, 90, 160, 70) if sel else QColor(40, 40, 40, 45)))
        else:
            painter.setBrush(Qt.NoBrush)
        pen = QPen(QColor("#1565c0") if sel else (QColor("#888") if self.locked else QColor("#202020")), 0)
        pen.setCosmetic(True)
        if sel:
            pen.setWidthF(1.6)
        painter.setPen(pen)
        painter.drawPath(self.path())

    def shape(self):
        # make thin open lines easy to click
        if self.closed:
            return self.path()
        from PySide6.QtGui import QPainterPathStroker
        s = QPainterPathStroker()
        sc = self.sceneTransform().m11() or 1
        s.setWidth(2.0 / max(abs(sc), 1e-6))
        return s.createStroke(self.path())

    # -- snapping while dragging ---------------------------------
    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and self.scene() is not None:
            sc = self.scene()
            if getattr(sc, "snap", False) and len(sc.selectedItems()) <= 1:
                g = sc.grid
                br = self.sceneBoundingRect()
                dx = value.x() - self.pos().x(); dy = value.y() - self.pos().y()
                nl = br.left() + dx; nt = br.top() + dy
                sl = round(nl / g) * g; st = round(nt / g) * g
                return QPointF(value.x() + (sl - nl), value.y() + (st - nt))
        return super().itemChange(change, value)

    # -- serialization --------------------------------------------
    def to_dict(self):
        return {
            "kind": self.kind, "name": self.name, "meta": self.meta,
            "path": path_to_list(self.path()),
            "transform": transform_to_list(self.sceneTransform()),
            "locked": self.locked, "visible": self.isVisible(),
        }

    @classmethod
    def from_dict(cls, d):
        it = cls(list_to_path(d["path"]), d.get("kind", "path"), d.get("meta"), d.get("name"))
        it.setTransform(list_to_transform(d["transform"]))
        it.set_locked(d.get("locked", False))
        it.setVisible(d.get("visible", True))
        return it


def bake_transform(item: VectorItem):
    """Collapse pos into the transform so sceneTransform == transform."""
    t = item.sceneTransform()
    item.setPos(0, 0)
    item.setTransform(t)


def apply_scene_transform(items, m: QTransform, originals=None):
    for it in items:
        base = originals[it] if originals else it.sceneTransform()
        it.setPos(0, 0)
        it.setTransform(base * m)


def scale_about(sx, sy, ax, ay) -> QTransform:
    return QTransform.fromTranslate(-ax, -ay) * QTransform.fromScale(sx, sy) * QTransform.fromTranslate(ax, ay)


def rotate_about(deg, ax, ay) -> QTransform:
    r = QTransform(); r.rotate(deg)
    return QTransform.fromTranslate(-ax, -ay) * r * QTransform.fromTranslate(ax, ay)


def united_rect(items) -> QRectF:
    r = QRectF()
    for it in items:
        r = r.united(it.sceneBoundingRect()) if not r.isNull() else it.sceneBoundingRect()
    return r


# -- primitive shape builders (mm) --------------------------------
def rect_path(w, h):
    p = QPainterPath(); p.moveTo(0, 0); p.lineTo(w, 0); p.lineTo(w, h); p.lineTo(0, h); p.closeSubpath()
    return p


def ellipse_path(w, h):
    p = QPainterPath(); p.addEllipse(QRectF(0, 0, w, h))
    return p


def polygon_path(sides, r, star=False):
    p = QPainterPath()
    n = sides * (2 if star else 1)
    for i in range(n):
        a = -math.pi / 2 + i * 2 * math.pi / n
        rr = r if (not star or i % 2 == 0) else r * 0.45
        x, y = rr * math.cos(a), rr * math.sin(a)
        p.moveTo(x, y) if i == 0 else p.lineTo(x, y)
    p.closeSubpath()
    return p


def smooth_polyline(points, closed=False):
    """Catmull-Rom -> cubic bezier."""
    p = QPainterPath()
    if len(points) < 3:
        if points:
            p.moveTo(points[0])
            for q in points[1:]:
                p.lineTo(q)
        return p
    pts = list(points)
    n = len(pts)
    p.moveTo(pts[0])
    rng = range(n) if closed else range(n - 1)
    for i in rng:
        p0 = pts[(i - 1) % n] if (closed or i > 0) else pts[i]
        p1 = pts[i]; p2 = pts[(i + 1) % n]
        p3 = pts[(i + 2) % n] if (closed or i + 2 < n) else p2
        c1 = p1 + (p2 - p0) / 6.0
        c2 = p2 - (p3 - p1) / 6.0
        p.cubicTo(c1, c2, p2)
    if closed:
        p.closeSubpath()
    return p
