"""Cut job generation: flattening, ordering, overcut, blade-offset compensation, CAMM-GL I / HPGL output."""
import math
from dataclasses import dataclass, field
from PySide6.QtGui import QTransform

FLAT_SCALE = 40.0  # flatten at plotter resolution (0.025 mm)


@dataclass
class CutSettings:
    material_width: float = 600.0     # mm (across the roll)
    language: str = "CAMM-GL I"       # or "HPGL"
    steps_per_mm: float = 40.0
    origin_x: float = 0.0             # mm offset
    origin_y: float = 0.0
    rotate: bool = False              # swap axes
    mirror: bool = False              # flip along feed
    sort_mode: str = "inside"         # none | nearest | inside
    overcut: float = 0.0              # mm
    blade_offset: float = 0.0         # mm, 0 = off
    send_speed: bool = False
    speed: int = 10                   # cm/s (VS)
    send_force: bool = False
    force: int = 80                   # value for force command
    force_cmd: str = "FS{v};"
    end_action: str = "advance"       # advance | home | stay
    pen_test: bool = False
    copies: int = 1
    copy_gap: float = 10.0


def _dedupe(pts, eps=1e-4):
    out = []
    for p in pts:
        if not out or abs(p[0] - out[-1][0]) > eps or abs(p[1] - out[-1][1]) > eps:
            out.append(p)
    return out


def items_to_polylines(items):
    """Return list of (points[mm], closed) in scene coordinates."""
    res = []
    up = QTransform.fromScale(FLAT_SCALE, FLAT_SCALE)
    for it in items:
        if not it.isVisible():
            continue
        polys = it.scene_path().toSubpathPolygons(up)
        for poly in polys:
            pts = _dedupe([(p.x() / FLAT_SCALE, p.y() / FLAT_SCALE) for p in poly])
            if len(pts) < 2:
                continue
            closed = math.dist(pts[0], pts[-1]) < 0.02
            if it.closed and not closed and len(pts) > 2:
                pts.append(pts[0]); closed = True
            res.append((pts, closed))
    return res


def _bbox(pts):
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _contains(a, b):
    return a[0] <= b[0] and a[1] <= b[1] and a[2] >= b[2] and a[3] >= b[3] and a != b


def _rotate_start(pts, pos):
    """For a closed polyline, start at vertex closest to pos."""
    ring = pts[:-1]
    i = min(range(len(ring)), key=lambda k: (ring[k][0] - pos[0]) ** 2 + (ring[k][1] - pos[1]) ** 2)
    ring = ring[i:] + ring[:i]
    return ring + [ring[0]]


def order_polylines(polys, mode, start=(0.0, 0.0)):
    if mode == "none" or len(polys) < 2:
        return polys
    boxes = [_bbox(p[0]) for p in polys]
    remaining = set(range(len(polys)))
    pos = start
    out = []
    while remaining:
        if mode == "inside":
            cand = [i for i in remaining if not any(_contains(boxes[i], boxes[j]) for j in remaining if j != i)]
            if not cand:
                cand = list(remaining)
        else:
            cand = list(remaining)

        def dist(i):
            pts, closed = polys[i]
            if closed:
                return min((p[0] - pos[0]) ** 2 + (p[1] - pos[1]) ** 2 for p in pts)
            return (pts[0][0] - pos[0]) ** 2 + (pts[0][1] - pos[1]) ** 2
        i = min(cand, key=dist)
        remaining.discard(i)
        pts, closed = polys[i]
        if closed and len(pts) > 3:
            pts = _rotate_start(pts, pos)
        out.append((pts, closed))
        pos = pts[-1]
    return out


def add_overcut(pts, closed, length):
    if not closed or length <= 0 or len(pts) < 3:
        return pts
    out = list(pts)
    remain = length
    for i in range(1, len(pts)):
        a, b = pts[i - 1], pts[i]
        seg = math.dist(a, b)
        if seg <= 1e-9:
            continue
        if seg >= remain:
            t = remain / seg
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            return out
        out.append(b)
        remain -= seg
    return out


def blade_compensate(pts, closed, r, min_angle_deg=8.0):
    """Drag-knife offset compensation: holder path so the trailing tip follows pts."""
    if r <= 0 or len(pts) < 2:
        return pts
    segs = []
    for i in range(1, len(pts)):
        dx, dy = pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]
        L = math.hypot(dx, dy)
        if L > 1e-6:
            segs.append((pts[i - 1], pts[i], (dx / L, dy / L)))
    if not segs:
        return pts
    out = []

    def arc(c, d1, d2):
        a1 = math.atan2(d1[1], d1[0]); a2 = math.atan2(d2[1], d2[0])
        da = (a2 - a1 + math.pi) % (2 * math.pi) - math.pi
        if abs(math.degrees(da)) < min_angle_deg:
            return []
        n = max(2, int(abs(da) / math.radians(10)))
        return [(c[0] + r * math.cos(a1 + da * k / n), c[1] + r * math.sin(a1 + da * k / n)) for k in range(1, n + 1)]

    a0, b0, d0 = segs[0]
    out.append((a0[0] + r * d0[0], a0[1] + r * d0[1]))
    for k, (a, b, d) in enumerate(segs):
        out.append((b[0] + r * d[0], b[1] + r * d[1]))
        if k + 1 < len(segs):
            out.extend(arc(b, d, segs[k + 1][2]))
    if closed:
        out.extend(arc(segs[-1][1], segs[-1][2], d0))
    return out


@dataclass
class CutJob:
    polylines: list            # processed polylines in scene mm (ordered)
    commands: str
    cut_length: float          # mm
    travel_length: float       # mm
    bounds_ok: bool
    bbox: tuple


def to_plotter(pt, s: CutSettings):
    """scene mm -> plotter steps."""
    x, y = pt[0] + s.origin_x, pt[1] + s.origin_y
    if s.rotate:
        px, py = y, x
    else:
        px, py = x, s.material_width - y   # scene y down; plotter Y measured from the near edge
    if s.mirror:
        px = -px
    return int(round(px * s.steps_per_mm)), int(round(py * s.steps_per_mm))


def build_job(items, s: CutSettings) -> CutJob:
    polys = items_to_polylines(items)
    if s.copies > 1 and polys:
        bb = _bbox([p for pl, _ in polys for p in pl])
        w = bb[2] - bb[0] + s.copy_gap
        base = list(polys)
        for c in range(1, s.copies):
            polys += [([(x + w * c, y) for x, y in pl], cl) for pl, cl in base]
    polys = order_polylines(polys, s.sort_mode)
    processed = []
    for pts, closed in polys:
        pts2 = add_overcut(pts, closed, s.overcut)
        pts2 = blade_compensate(pts2, closed, s.blade_offset)
        processed.append(pts2)

    cut = travel = 0.0
    pos = (0.0, 0.0)
    allpts = [p for pl in processed for p in pl]
    bbox = _bbox(allpts) if allpts else (0, 0, 0, 0)
    bounds_ok = bool(allpts) and bbox[0] + s.origin_x >= -0.01 and bbox[1] + s.origin_y >= -0.01 and \
        bbox[3] + s.origin_y <= s.material_width + 0.01

    sep = ","
    lines = []
    if s.language == "CAMM-GL I":
        lines.append(";IN;PA;")
    else:
        lines.append("IN;PA;SP1;")
    if s.pen_test:
        lines.append(f"VS{int(min(s.speed, 5))};")
    elif s.send_speed:
        lines.append(f"VS{int(s.speed)};")
    if s.send_force:
        lines.append(s.force_cmd.replace("{v}", str(int(s.force))))
    for pl in processed:
        travel += math.dist(pos, pl[0])
        x, y = to_plotter(pl[0], s)
        lines.append(f"PU{x}{sep}{y};")
        coords = [to_plotter(p, s) for p in pl[1:]]
        for i in range(0, len(coords), 60):
            chunk = coords[i:i + 60]
            lines.append("PD" + sep.join(f"{a}{sep}{b}" for a, b in chunk) + ";")
        for i in range(1, len(pl)):
            cut += math.dist(pl[i - 1], pl[i])
        pos = pl[-1]
    if s.end_action == "advance" and allpts:
        end = to_plotter((bbox[2] + 10.0, s.material_width), s) if not s.rotate else to_plotter((0, bbox[2] + 10.0), s)
        lines.append(f"PU{end[0]}{sep}{end[1]};")
    elif s.end_action == "home":
        lines.append("PU0,0;")
    else:
        lines.append("PU;")
    return CutJob(processed, "\n".join(lines) + "\n", cut, travel, bounds_ok, bbox)


def frame_commands(bbox, s: CutSettings):
    """Move around the job's bounding box with the pen up (placement check)."""
    x0, y0, x1, y1 = bbox
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    cmds = [";IN;PA;" if s.language == "CAMM-GL I" else "IN;PA;"]
    for p in pts:
        x, y = to_plotter(p, s)
        cmds.append(f"PU{x},{y};")
    cmds.append("PU0,0;")
    return "\n".join(cmds) + "\n"
