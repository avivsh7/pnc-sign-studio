"""Design scene, view (tools, zoom/pan, selection handles) and rulers."""
import math
from PySide6.QtCore import Qt, QPointF, QRectF, Signal, QLineF
from PySide6.QtGui import (QPainter, QPen, QColor, QBrush, QPainterPath, QTransform, QFont, QCursor)
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView, QWidget, QGraphicsPathItem

from .model import (VectorItem, rect_path, ellipse_path, polygon_path, scale_about, rotate_about,
                    apply_scene_transform, united_rect)


class DesignScene(QGraphicsScene):
    def __init__(self):
        super().__init__()
        self.page_w = 1000.0   # job length (along feed)
        self.page_h = 600.0    # material (roll) width
        self.grid = 10.0
        self.show_grid = True
        self.snap = False
        self._update_rect()

    def set_page(self, w, h):
        self.page_w, self.page_h = float(w), float(h)
        self._update_rect()
        self.update()

    def _update_rect(self):
        m = max(self.page_w, self.page_h) * 0.5 + 200
        self.setSceneRect(-m, -m, self.page_w + 2 * m, self.page_h + 2 * m)

    def vector_items(self):
        its = [i for i in self.items() if isinstance(i, VectorItem)]
        its.sort(key=lambda i: i.zValue())
        return its

    def drawBackground(self, painter, rect):
        painter.fillRect(rect, QColor("#c9ccd1"))
        page = QRectF(0, 0, self.page_w, self.page_h)
        painter.fillRect(page.translated(2, 2), QColor(0, 0, 0, 40))
        painter.fillRect(page, QColor("white"))
        if self.show_grid:
            vis = rect.intersected(page)
            g = self.grid
            scale = painter.worldTransform().m11()
            while g * scale < 6:
                g *= 5
            pen = QPen(QColor(225, 228, 235), 0); pen.setCosmetic(True)
            pen_major = QPen(QColor(200, 205, 215), 0); pen_major.setCosmetic(True)
            x = math.floor(vis.left() / g) * g
            while x <= vis.right():
                painter.setPen(pen_major if abs((x / g) % 10) < 1e-6 else pen)
                painter.drawLine(QLineF(x, vis.top(), x, vis.bottom()))
                x += g
            y = math.floor(vis.top() / g) * g
            while y <= vis.bottom():
                painter.setPen(pen_major if abs((y / g) % 10) < 1e-6 else pen)
                painter.drawLine(QLineF(vis.left(), y, vis.right(), y))
                y += g
        pen = QPen(QColor("#2e7d32"), 0); pen.setCosmetic(True); pen.setWidthF(1.5)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(page)


HANDLE_PX = 8


class DesignView(QGraphicsView):
    mouseMoved = Signal(float, float)
    zoomChanged = Signal(float)
    viewChanged = Signal()
    itemCreated = Signal(object)
    changed = Signal()            # geometry changed by user interaction (for undo)
    textRequested = Signal(float, float)
    toolFinished = Signal()

    def __init__(self, scene: DesignScene):
        super().__init__(scene)
        self.setLayoutDirection(Qt.LeftToRight)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setMouseTracking(True)
        self.tool = "select"
        self.polygon_sides = 6
        self.polygon_star = False
        self._start = None
        self._temp = None
        self._poly_pts = []
        self._pan_last = None
        self._handle_drag = None
        self._press_pos = None
        self.set_tool("select")
        self.horizontalScrollBar().valueChanged.connect(lambda _: self.viewChanged.emit())
        self.verticalScrollBar().valueChanged.connect(lambda _: self.viewChanged.emit())
        scene.selectionChanged.connect(self.viewport().update)

    # ----------------------------------------------------- helpers
    def zoom(self):
        return self.transform().m11()

    def set_zoom(self, z):
        z = max(0.02, min(z, 200))
        t = QTransform.fromScale(z, z)
        self.setTransform(t)
        self.zoomChanged.emit(z); self.viewChanged.emit()

    def zoom_by(self, f):
        self.set_zoom(self.zoom() * f)

    def fit_rect(self, r: QRectF):
        if r.isEmpty():
            return
        self.fitInView(r.adjusted(-10, -10, 10, 10), Qt.KeepAspectRatio)
        self.zoomChanged.emit(self.zoom()); self.viewChanged.emit()

    def fit_page(self):
        s = self.scene()
        self.fit_rect(QRectF(0, 0, s.page_w, s.page_h))

    def snap_pt(self, p: QPointF, force=False):
        s = self.scene()
        if s.snap or force:
            g = s.grid
            return QPointF(round(p.x() / g) * g, round(p.y() / g) * g)
        return p

    def set_tool(self, tool):
        self._cancel_temp()
        self.tool = tool
        if tool == "select":
            self.setDragMode(QGraphicsView.RubberBandDrag)
            self.viewport().setCursor(Qt.ArrowCursor)
        elif tool == "pan":
            self.setDragMode(QGraphicsView.ScrollHandDrag)
        else:
            self.setDragMode(QGraphicsView.NoDrag)
            self.viewport().setCursor(Qt.CrossCursor)

    def _cancel_temp(self):
        if self._temp is not None:
            self.scene().removeItem(self._temp)
            self._temp = None
        self._start = None
        self._poly_pts = []

    def _temp_item(self, path):
        if self._temp is None:
            self._temp = QGraphicsPathItem()
            pen = QPen(QColor("#e65100"), 0); pen.setCosmetic(True); pen.setStyle(Qt.DashLine)
            self._temp.setPen(pen)
            self._temp.setZValue(1e9)
            self.scene().addItem(self._temp)
        self._temp.setPath(path)

    # ----------------------------------------------------- selection handles
    def _sel_items(self):
        return [i for i in self.scene().selectedItems() if isinstance(i, VectorItem)]

    def _handles(self):
        items = self._sel_items()
        if not items:
            return {}, None
        r = united_rect(items)
        z = self.zoom()
        off = 4 / z
        r = r.adjusted(-off, -off, off, off)
        c = r.center()
        h = {
            "tl": r.topLeft(), "tr": r.topRight(), "bl": r.bottomLeft(), "br": r.bottomRight(),
            "t": QPointF(c.x(), r.top()), "b": QPointF(c.x(), r.bottom()),
            "l": QPointF(r.left(), c.y()), "r": QPointF(r.right(), c.y()),
            "rot": QPointF(c.x(), r.top() - 24 / z),
        }
        return h, r

    def _hit_handle(self, view_pos):
        h, _ = self._handles()
        for k, p in h.items():
            vp = self.mapFromScene(p)
            if abs(vp.x() - view_pos.x()) <= HANDLE_PX and abs(vp.y() - view_pos.y()) <= HANDLE_PX:
                return k
        return None

    def drawForeground(self, painter, rect):
        if self.tool != "select":
            return
        h, r = self._handles()
        if not h:
            return
        if any(i.locked for i in self._sel_items()):
            pen = QPen(QColor("#9e9e9e"), 0); pen.setCosmetic(True); pen.setStyle(Qt.DashLine)
            painter.setPen(pen); painter.setBrush(Qt.NoBrush); painter.drawRect(r)
            return
        z = self.zoom()
        pen = QPen(QColor("#1565c0"), 0); pen.setCosmetic(True); pen.setStyle(Qt.DashLine)
        painter.setPen(pen); painter.setBrush(Qt.NoBrush)
        painter.drawRect(r)
        painter.drawLine(h["t"], h["rot"])
        s = HANDLE_PX / z
        pen.setStyle(Qt.SolidLine); painter.setPen(pen)
        for k, p in h.items():
            if k == "rot":
                painter.setBrush(QColor("#ffb300"))
                painter.drawEllipse(p, s * 0.6, s * 0.6)
            else:
                painter.setBrush(QColor("white"))
                painter.drawRect(QRectF(p.x() - s / 2, p.y() - s / 2, s, s))

    # ----------------------------------------------------- events
    def wheelEvent(self, e):
        if e.modifiers() & Qt.ShiftModifier:
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - e.angleDelta().y())
            return
        f = 1.2 if e.angleDelta().y() > 0 else 1 / 1.2
        self.scale(f, f)
        self.zoomChanged.emit(self.zoom()); self.viewChanged.emit()

    def mousePressEvent(self, e):
        if e.button() == Qt.MiddleButton:
            self._pan_last = e.position(); self.viewport().setCursor(Qt.ClosedHandCursor)
            return
        sp = self.mapToScene(e.position().toPoint())
        if self.tool == "select" and e.button() == Qt.LeftButton:
            k = self._hit_handle(e.position())
            if k and not any(i.locked for i in self._sel_items()):
                items = self._sel_items()
                _, r = self._handles()
                self._handle_drag = {"key": k, "items": items, "rect": united_rect(items), "start": sp,
                                     "orig": {i: i.sceneTransform() for i in items}}
                return
            self._press_pos = e.position()
            super().mousePressEvent(e)
            return
        if self.tool == "pan":
            super().mousePressEvent(e); return
        if e.button() == Qt.RightButton and self.tool == "polyline":
            self._finish_polyline(); return
        if e.button() != Qt.LeftButton:
            return
        p = self.snap_pt(sp)
        if self.tool in ("rect", "ellipse", "line", "polygon"):
            self._start = p
        elif self.tool == "polyline":
            if not self._poly_pts:
                self._poly_pts = [p]
            else:
                self._poly_pts[-1] = p
            self._poly_pts.append(p)
        elif self.tool == "text":
            self.textRequested.emit(p.x(), p.y())

    def mouseMoveEvent(self, e):
        sp = self.mapToScene(e.position().toPoint())
        self.mouseMoved.emit(sp.x(), sp.y())
        if self._pan_last is not None:
            d = e.position() - self._pan_last
            self._pan_last = e.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(d.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(d.y()))
            return
        if self._handle_drag:
            self._drag_handle(sp, e.modifiers())
            return
        if self.tool == "select":
            k = self._hit_handle(e.position())
            cur = {"tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor, "tr": Qt.SizeBDiagCursor,
                   "bl": Qt.SizeBDiagCursor, "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor,
                   "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor, "rot": Qt.PointingHandCursor}.get(k)
            self.viewport().setCursor(cur if cur else Qt.ArrowCursor)
            super().mouseMoveEvent(e)
            return
        if self.tool == "pan":
            super().mouseMoveEvent(e); return
        p = self.snap_pt(sp)
        if self._start is not None:
            a = self._start
            if self.tool in ("rect", "ellipse"):
                w, h = p.x() - a.x(), p.y() - a.y()
                if e.modifiers() & Qt.ShiftModifier:
                    m = max(abs(w), abs(h)); w = math.copysign(m, w); h = math.copysign(m, h)
                r = QRectF(a, QPointF(a.x() + w, a.y() + h)).normalized()
                path = QPainterPath()
                path.addRect(r) if self.tool == "rect" else path.addEllipse(r)
                self._temp_item(path)
            elif self.tool == "line":
                path = QPainterPath(a); path.lineTo(self._constrain(a, p, e.modifiers())); self._temp_item(path)
            elif self.tool == "polygon":
                rr = QLineF(a, p).length()
                path = polygon_path(self.polygon_sides, rr, self.polygon_star); path.translate(a)
                self._temp_item(path)
        elif self.tool == "polyline" and self._poly_pts:
            path = QPainterPath(self._poly_pts[0])
            for q in self._poly_pts[1:-1]:
                path.lineTo(q)
            path.lineTo(self._constrain(self._poly_pts[-2], p, e.modifiers()) if len(self._poly_pts) > 1 else p)
            self._poly_pts[-1] = self._constrain(self._poly_pts[-2], p, e.modifiers()) if len(self._poly_pts) > 1 else p
            self._temp_item(path)

    def _constrain(self, a, p, mods):
        if not (mods & Qt.ShiftModifier):
            return p
        ang = math.atan2(p.y() - a.y(), p.x() - a.x())
        ang = round(ang / (math.pi / 4)) * (math.pi / 4)
        L = QLineF(a, p).length()
        return QPointF(a.x() + L * math.cos(ang), a.y() + L * math.sin(ang))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MiddleButton:
            self._pan_last = None
            self.set_tool(self.tool) if self.tool != "select" else self.viewport().setCursor(Qt.ArrowCursor)
            return
        if self._handle_drag:
            self._handle_drag = None
            self.changed.emit()
            self.viewport().update()
            return
        if self.tool in ("select", "pan"):
            super().mouseReleaseEvent(e)
            if self.tool == "select" and self._press_pos is not None:
                if (e.position() - self._press_pos).manhattanLength() > 1:
                    self.changed.emit()
            self._press_pos = None
            self.viewport().update()
            return
        if self._start is not None and e.button() == Qt.LeftButton:
            a = self._start
            p = self.snap_pt(self.mapToScene(e.position().toPoint()))
            self._cancel_temp()
            item = None
            if self.tool in ("rect", "ellipse"):
                w, h = p.x() - a.x(), p.y() - a.y()
                if e.modifiers() & Qt.ShiftModifier:
                    m = max(abs(w), abs(h)); w = math.copysign(m, w); h = math.copysign(m, h)
                r = QRectF(a, QPointF(a.x() + w, a.y() + h)).normalized()
                if r.width() > 0.2 and r.height() > 0.2:
                    path = rect_path(r.width(), r.height()) if self.tool == "rect" else ellipse_path(r.width(), r.height())
                    item = VectorItem(path, self.tool)
                    item.setTransform(QTransform.fromTranslate(r.left(), r.top()))
            elif self.tool == "line":
                p = self._constrain(a, p, e.modifiers())
                if QLineF(a, p).length() > 0.2:
                    path = QPainterPath(a); path.lineTo(p)
                    item = VectorItem(path, "line")
            elif self.tool == "polygon":
                rr = QLineF(a, p).length()
                if rr > 0.2:
                    item = VectorItem(polygon_path(self.polygon_sides, rr, self.polygon_star), "polygon")
                    item.setTransform(QTransform.fromTranslate(a.x(), a.y()))
            if item:
                self.itemCreated.emit(item)

    def mouseDoubleClickEvent(self, e):
        if self.tool == "polyline":
            self._finish_polyline(); return
        if self.tool == "select":
            it = self.itemAt(e.position().toPoint())
            if isinstance(it, VectorItem) and it.kind == "text":
                self.textRequested.emit(float("nan"), float("nan"))
                return
        super().mouseDoubleClickEvent(e)

    def keyPressEvent(self, e):
        if self.tool == "polyline":
            if e.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._finish_polyline(); return
            if e.key() == Qt.Key_Escape:
                self._cancel_temp(); return
        if e.key() == Qt.Key_Escape:
            self._cancel_temp()
            self.scene().clearSelection()
            self.toolFinished.emit()
            return
        if self.tool == "select" and e.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            step = 10.0 if e.modifiers() & Qt.ShiftModifier else (0.1 if e.modifiers() & Qt.ControlModifier else 1.0)
            dx = {Qt.Key_Left: -step, Qt.Key_Right: step}.get(e.key(), 0)
            dy = {Qt.Key_Up: -step, Qt.Key_Down: step}.get(e.key(), 0)
            items = [i for i in self._sel_items() if not i.locked]
            if items:
                for i in items:
                    i.moveBy(dx, dy)
                self.changed.emit(); self.viewport().update()
            return
        super().keyPressEvent(e)

    def _finish_polyline(self):
        pts = self._poly_pts[:-1] if len(self._poly_pts) > 2 else self._poly_pts
        # remove duplicate trailing point created by double click
        clean = []
        for q in pts:
            if not clean or QLineF(clean[-1], q).length() > 0.05:
                clean.append(q)
        self._cancel_temp()
        if len(clean) >= 2:
            path = QPainterPath(clean[0])
            for q in clean[1:]:
                path.lineTo(q)
            if len(clean) > 2 and QLineF(clean[0], clean[-1]).length() < max(1.0, 6 / self.zoom()):
                path.closeSubpath()
            self.itemCreated.emit(VectorItem(path, "polyline"))

    def _drag_handle(self, sp, mods):
        d = self._handle_drag
        r: QRectF = d["rect"]
        k = d["key"]
        if k == "rot":
            c = r.center()
            a0 = math.degrees(math.atan2(d["start"].y() - c.y(), d["start"].x() - c.x()))
            a1 = math.degrees(math.atan2(sp.y() - c.y(), sp.x() - c.x()))
            ang = a1 - a0
            if mods & Qt.ShiftModifier:
                ang = round(ang / 15) * 15
            apply_scene_transform(d["items"], rotate_about(ang, c.x(), c.y()), d["orig"])
            self.scene().update(); self.viewport().update()
            return
        anchors = {"tl": r.bottomRight(), "tr": r.bottomLeft(), "bl": r.topRight(), "br": r.topLeft(),
                   "t": QPointF(r.center().x(), r.bottom()), "b": QPointF(r.center().x(), r.top()),
                   "l": QPointF(r.right(), r.center().y()), "r": QPointF(r.left(), r.center().y())}
        a = anchors[k]
        sp = self.snap_pt(sp)
        w0 = r.width() or 1e-6; h0 = r.height() or 1e-6
        sx = sy = 1.0
        if k in ("tl", "tr", "bl", "br", "l", "r"):
            sx = (sp.x() - a.x()) / ((r.right() if "r" in k else r.left()) - a.x() or 1e-6)
        if k in ("tl", "tr", "bl", "br", "t", "b"):
            sy = (sp.y() - a.y()) / ((r.bottom() if "b" in k else r.top()) - a.y() or 1e-6)
        if len(k) == 2 and not (mods & Qt.ShiftModifier):   # corners keep proportions (Shift = free)
            s = max(abs(sx), abs(sy))
            sx = math.copysign(s, sx); sy = math.copysign(s, sy)
        if abs(sx) < 1e-3: sx = 1e-3
        if abs(sy) < 1e-3: sy = 1e-3
        apply_scene_transform(d["items"], scale_about(sx, sy, a.x(), a.y()), d["orig"])
        self.scene().update(); self.viewport().update()


class Ruler(QWidget):
    def __init__(self, view: DesignView, horizontal: bool):
        super().__init__()
        self.view = view
        self.horizontal = horizontal
        self.cursor_pos = None
        self.setFixedHeight(22) if horizontal else self.setFixedWidth(22)
        view.viewChanged.connect(self.update)
        view.mouseMoved.connect(self._mm)

    def _mm(self, x, y):
        self.cursor_pos = x if self.horizontal else y
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#eceff1"))
        p.setPen(QColor("#90a4ae"))
        z = self.view.zoom()
        vp = self.view.viewport()
        off = vp.mapToGlobal(QPointF(0, 0)).toPoint() - self.mapToGlobal(QPointF(0, 0)).toPoint()
        if self.horizontal:
            s0 = self.view.mapToScene(0, 0).x(); s1 = self.view.mapToScene(vp.width(), 0).x()
            length = self.width()
        else:
            s0 = self.view.mapToScene(0, 0).y(); s1 = self.view.mapToScene(0, vp.height()).y()
            length = self.height()
        step = 1
        for c in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000):
            step = c
            if c * z >= 60:
                break
        minor = step / 10 if step >= 10 else step / 5
        f = QFont(); f.setPixelSize(9); p.setFont(f)
        v = math.floor(s0 / minor) * minor
        while v <= s1:
            pix = (v - s0) * z + (off.x() if self.horizontal else off.y())
            major = abs(round(v / step) * step - v) < minor / 2
            ln = 10 if major else 4
            if self.horizontal:
                p.drawLine(int(pix), 22 - ln, int(pix), 22)
                if major:
                    p.drawText(int(pix) + 2, 10, f"{round(v):g}")
            else:
                p.drawLine(22 - ln, int(pix), 22, int(pix))
                if major:
                    p.save(); p.translate(10, int(pix) - 2); p.rotate(-90); p.drawText(0, 0, f"{round(v):g}"); p.restore()
            v += minor
        if self.cursor_pos is not None:
            pix = (self.cursor_pos - s0) * z + (off.x() if self.horizontal else off.y())
            p.setPen(QColor("#d32f2f"))
            if self.horizontal:
                p.drawLine(int(pix), 0, int(pix), 22)
            else:
                p.drawLine(0, int(pix), 22, int(pix))
        p.end()
