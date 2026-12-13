"""Render the app icon to installer/app.ico (run with QT_QPA_PLATFORM=offscreen)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QSize
app = QApplication([])
from app.mainwindow import make_icon
pm = make_icon("cut", 256).pixmap(QSize(256, 256))
out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "installer", "app.ico")
assert pm.save(out, "ICO"), "ico save failed"
print("saved", out)
