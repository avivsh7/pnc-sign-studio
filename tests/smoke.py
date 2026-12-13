"""Headless smoke test: builds UI, creates shapes + Hebrew text, generates a cut job, round-trips files."""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QTransform
from PySide6.QtWidgets import QApplication
app = QApplication(sys.argv); app.setLayoutDirection(Qt.RightToLeft)
from app.mainwindow import MainWindow
from app.model import VectorItem, rect_path
from app.cutting import CutSettings, build_job
from app import fileio
w = MainWindow(); w.show(); app.processEvents()
meta = dict(text="שלום 123", family="Arial", bold=False, italic=False, height=50, spacing=100,
            line_spacing=1.25, align="right", weld=False)
t = VectorItem(w._make_text(meta), "text", meta); t.setTransform(QTransform.fromTranslate(20, 20))
r = VectorItem(rect_path(100, 50), "rect"); r.setTransform(QTransform.fromTranslate(200, 100))
w._add_items([t, r])
job = build_job(w.items(), CutSettings(material_width=600, overcut=1, blade_offset=0.25))
assert job.polylines and job.bounds_ok and job.commands.startswith(";IN;"), "job failed"
d = tempfile.mkdtemp()
fileio.export_svg(os.path.join(d, "a.svg"), w.items(), 1000, 600)
assert fileio.import_svg(os.path.join(d, "a.svg"))
fileio.export_dxf(os.path.join(d, "a.dxf"), w.items(), 600)
assert fileio.import_dxf(os.path.join(d, "a.dxf"))
with open(os.path.join(d, "a.plt"), "w") as f:
    f.write(job.commands)
assert fileio.import_plt(os.path.join(d, "a.plt"))
w.dirty = False
print("SMOKE OK", len(job.polylines), "paths")
