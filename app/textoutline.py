"""Convert text (incl. Hebrew RTL) to outline paths, independent of installed fonts after conversion."""
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QFont, QTextLayout, QPainterPath, QTextOption, QTransform


def _line_path(text, font):
    p = QPainterPath()
    if not text.strip():
        return p
    layout = QTextLayout(text, font)
    opt = QTextOption()
    opt.setTextDirection(Qt.LayoutDirectionAuto)
    layout.setTextOption(opt)
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(1_000_000)
    layout.endLayout()
    for run in layout.glyphRuns():
        raw = run.rawFont()
        for gi, pos in zip(run.glyphIndexes(), run.positions()):
            gp = raw.pathForGlyph(gi)
            gp.translate(pos)
            p.addPath(gp)
    return p


def text_to_path(text, family="Arial", bold=False, italic=False, height_mm=30.0,
                 letter_spacing=100.0, line_spacing=1.25, align="right", weld=False):
    font = QFont(family)
    font.setPixelSize(200)
    font.setBold(bold)
    font.setItalic(italic)
    if abs(letter_spacing - 100) > 0.01:
        font.setLetterSpacing(QFont.PercentageSpacing, letter_spacing)
    lines = [_line_path(t, font) for t in text.split("\n")]
    widths = [l.boundingRect().width() if not l.isEmpty() else 0 for l in lines]
    maxw = max(widths) if widths else 0
    total = QPainterPath()
    pitch = 200 * line_spacing
    for i, (lp, w) in enumerate(zip(lines, widths)):
        if lp.isEmpty():
            continue
        br = lp.boundingRect()
        if align == "right":
            dx = maxw - w
        elif align == "center":
            dx = (maxw - w) / 2
        else:
            dx = 0
        lp.translate(-br.left() + dx, i * pitch)
        total.addPath(lp)
    if total.isEmpty():
        return total
    if weld:
        total = total.simplified()
    br = total.boundingRect()
    s = height_mm / br.height() if br.height() > 0 else 1
    t = QTransform.fromTranslate(-br.left(), -br.top()) * QTransform.fromScale(s, s)
    out = t.map(total)
    out.setFillRule(Qt.WindingFill)
    return out
