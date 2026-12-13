"""Import / export: SVG, DXF, PLT (HPGL / CAMM-GL) and the native .pnc project."""
import json
import math
import re
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPainterPath, QTransform

from .model import VectorItem, path_to_list, split_subpaths

STEPS_PER_MM = 40.0


# ------------------------------------------------------------ SVG
def import_svg(filename):
    from svgelements import SVG, Shape, Path, Move, Line, Close, CubicBezier, QuadraticBezier, Arc, Text
    svg = SVG.parse(filename, ppi=25.4)  # 1 user unit -> mm
    paths = []
    for el in svg.elements():
        if isinstance(el, Text) or not isinstance(el, Shape):
            continue
        try:
            if not el.values.get("visibility", "visible") == "visible":
                continue
        except Exception:
            pass
        sp = Path(el)
        try:
            sp.reify()
        except Exception:
            pass
        qp = QPainterPath()
        start = None
        for seg in sp:
            if isinstance(seg, Move):
                qp.moveTo(seg.end.x, seg.end.y); start = seg.end
            elif isinstance(seg, Close):
                qp.closeSubpath()
            elif isinstance(seg, Line):
                qp.lineTo(seg.end.x, seg.end.y)
            elif isinstance(seg, CubicBezier):
                qp.cubicTo(seg.control1.x, seg.control1.y, seg.control2.x, seg.control2.y, seg.end.x, seg.end.y)
            elif isinstance(seg, QuadraticBezier):
                qp.quadTo(seg.control.x, seg.control.y, seg.end.x, seg.end.y)
            elif isinstance(seg, Arc):
                for c in seg.as_cubic_curves():
                    qp.cubicTo(c.control1.x, c.control1.y, c.control2.x, c.control2.y, c.end.x, c.end.y)
        if qp.elementCount() > 1:
            paths.append(qp)
    return paths


def _path_d(path: QPainterPath):
    d = []
    for el in path_to_list(path):
        if el[0] == "M":
            d.append(f"M{el[1]:.3f},{el[2]:.3f}")
        elif el[0] == "L":
            d.append(f"L{el[1]:.3f},{el[2]:.3f}")
        else:
            d.append("C" + ",".join(f"{v:.3f}" for v in el[1:]))
    return " ".join(d)


def export_svg(filename, items, width_mm, height_mm):
    parts = [f'<?xml version="1.0" encoding="UTF-8"?>\n'
             f'<svg xmlns="http://www.w3.org/2000/svg" width="{width_mm:.3f}mm" height="{height_mm:.3f}mm" '
             f'viewBox="0 0 {width_mm:.3f} {height_mm:.3f}">']
    for it in items:
        parts.append(f'  <path d="{_path_d(it.scene_path())}" fill="none" stroke="black" stroke-width="0.2"/>')
    parts.append("</svg>\n")
    with open(filename, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))


# ------------------------------------------------------------ DXF
def import_dxf(filename):
    import ezdxf
    from ezdxf import path as ezpath
    from ezdxf.disassemble import recursive_decompose
    doc = ezdxf.readfile(filename)
    units = doc.header.get("$INSUNITS", 4)
    scale = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}.get(units, 1.0)
    paths = []
    for e in recursive_decompose(doc.modelspace()):
        if e.dxftype() in ("TEXT", "MTEXT", "DIMENSION", "HATCH", "POINT", "INSERT"):
            continue
        try:
            p = ezpath.make_path(e)
        except Exception:
            continue
        for sub in p.sub_paths():
            qp = QPainterPath()
            s = sub.start
            qp.moveTo(s.x * scale, -s.y * scale)
            for cmd in sub.commands():
                t = cmd.type.name
                if t == "LINE_TO":
                    qp.lineTo(cmd.end.x * scale, -cmd.end.y * scale)
                elif t == "CURVE3_TO":
                    qp.quadTo(cmd.ctrl.x * scale, -cmd.ctrl.y * scale, cmd.end.x * scale, -cmd.end.y * scale)
                elif t == "CURVE4_TO":
                    qp.cubicTo(cmd.ctrl1.x * scale, -cmd.ctrl1.y * scale, cmd.ctrl2.x * scale,
                               -cmd.ctrl2.y * scale, cmd.end.x * scale, -cmd.end.y * scale)
                elif t == "MOVE_TO":
                    qp.moveTo(cmd.end.x * scale, -cmd.end.y * scale)
            if qp.elementCount() > 1:
                paths.append(qp)
    return paths


def export_dxf(filename, items, height_mm):
    import ezdxf
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    for it in items:
        for poly in it.scene_path().toSubpathPolygons(QTransform.fromScale(10, 10)):
            pts = [(p.x() / 10, height_mm - p.y() / 10) for p in poly]
            if len(pts) >= 2:
                closed = math.dist(pts[0], pts[-1]) < 0.01
                msp.add_lwpolyline(pts[:-1] if closed else pts, close=closed)
    doc.saveas(filename)


# ------------------------------------------------------------ PLT (HPGL / CAMM-GL I)
def import_plt(filename):
    data = open(filename, "rb").read().decode("latin-1")
    cmds = re.findall(r"([A-Za-z]{2})([^A-Za-z;]*)", data)
    paths, cur = [], None
    x = y = 0.0
    pen_down = False
    absolute = True
    for name, args in cmds:
        name = name.upper()
        nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", args)]
        if name in ("IN", "DF"):
            absolute = True; pen_down = False
        elif name == "PA":
            absolute = True
        elif name == "PR":
            absolute = False
        if name in ("PU", "PD", "PA", "PR"):
            if name == "PU":
                pen_down = False
            elif name == "PD":
                pen_down = True
            for i in range(0, len(nums) - 1, 2):
                nx, ny = (nums[i], nums[i + 1]) if absolute else (x + nums[i], y + nums[i + 1])
                if pen_down:
                    if cur is None:
                        cur = QPainterPath(); cur.moveTo(x / STEPS_PER_MM, -y / STEPS_PER_MM)
                    cur.lineTo(nx / STEPS_PER_MM, -ny / STEPS_PER_MM)
                else:
                    if cur is not None and cur.elementCount() > 1:
                        paths.append(cur)
                    cur = None
                x, y = nx, ny
            if name == "PU" and cur is not None:
                if cur.elementCount() > 1:
                    paths.append(cur)
                cur = None
    if cur is not None and cur.elementCount() > 1:
        paths.append(cur)
    return paths


def export_plt(filename, data: str):
    with open(filename, "wb") as f:
        f.write(data.encode("ascii"))


# ------------------------------------------------------------ project
def save_project(filename, doc_settings, items):
    d = {"app": "PNC-1100 Sign Studio", "version": 1, "document": doc_settings,
         "items": [it.to_dict() for it in items]}
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)


def load_project(filename):
    with open(filename, "r", encoding="utf-8") as f:
        d = json.load(f)
    return d.get("document", {}), [VectorItem.from_dict(x) for x in d.get("items", [])]


def normalize_import(paths):
    """Return one combined bounding offset so imported art lands at origin."""
    if not paths:
        return paths
    total = QPainterPath()
    for p in paths:
        total.addPath(p)
    br = total.boundingRect()
    t = QTransform.fromTranslate(-br.left(), -br.top())
    return [t.map(p) for p in paths]
