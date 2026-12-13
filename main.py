import os
import sys

from PySide6.QtCore import Qt, QLocale, QTranslator, QLibraryInfo
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from app.mainwindow import MainWindow, make_icon


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("PNC-1100 Sign Studio")
    app.setOrganizationName("PNC1100")
    app.setLayoutDirection(Qt.RightToLeft)
    QLocale.setDefault(QLocale(QLocale.Hebrew, QLocale.Israel))
    tr = QTranslator(app)
    if tr.load(QLocale(QLocale.Hebrew), "qtbase", "_", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(tr)
    f = QFont("Segoe UI", 10) if sys.platform == "win32" else app.font()
    app.setFont(f)
    app.setStyle("Fusion")
    app.setWindowIcon(make_icon("cut"))
    w = MainWindow()
    w.show()
    for arg in sys.argv[1:]:
        if arg.lower().endswith(".pnc") and os.path.exists(arg):
            w.open_project(arg)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
