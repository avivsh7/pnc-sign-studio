"""Dialogs: document/material, text, communication settings, cut job."""
import math
from PySide6.QtCore import Qt, QRectF, QPointF, QSettings, QTimer
from PySide6.QtGui import QPen, QColor, QPainterPath, QFont, QBrush, QPainter
from PySide6.QtWidgets import (
    QDialog, QFormLayout, QDoubleSpinBox, QSpinBox, QDialogButtonBox, QVBoxLayout, QHBoxLayout,
    QComboBox, QLineEdit, QCheckBox, QPlainTextEdit, QFontComboBox, QLabel, QPushButton, QGroupBox,
    QGraphicsView, QGraphicsScene, QTabWidget, QWidget, QProgressBar, QMessageBox, QFileDialog,
    QRadioButton, QButtonGroup, QTextEdit)

from . import comm
from .cutting import CutSettings, build_job, frame_commands


def dspin(val, lo, hi, dec=1, suffix=" mm", step=1.0):
    s = QDoubleSpinBox(); s.setRange(lo, hi); s.setDecimals(dec); s.setValue(val); s.setSuffix(suffix)
    s.setSingleStep(step)
    return s


class DocumentDialog(QDialog):
    def __init__(self, parent, page_w, page_h, grid):
        super().__init__(parent)
        self.setWindowTitle("הגדרות מסמך וחומר")
        f = QFormLayout(self)
        self.roll = dspin(page_h, 10, 5000)
        self.length = dspin(page_w, 10, 50000)
        self.grid = dspin(grid, 0.5, 500, 1)
        presets = QComboBox()
        presets.addItems(["בחר רוחב גליל נפוץ...", "300 מ\"מ", "500 מ\"מ", "600 מ\"מ", "610 מ\"מ (24\")", "760 מ\"מ (30\")"])
        presets.currentIndexChanged.connect(self._preset)
        f.addRow("רוחב גליל החומר:", self.roll)
        f.addRow("", presets)
        f.addRow("אורך עבודה:", self.length)
        f.addRow("מרווח רשת:", self.grid)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("אישור"); bb.button(QDialogButtonBox.Cancel).setText("ביטול")
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        f.addRow(bb)

    def _preset(self, i):
        vals = {1: 300, 2: 500, 3: 600, 4: 610, 5: 760}
        if i in vals:
            self.roll.setValue(vals[i])


class TextDialog(QDialog):
    def __init__(self, parent, meta=None):
        super().__init__(parent)
        self.setWindowTitle("טקסט")
        meta = meta or {}
        st = QSettings("PNC1100", "SignStudio")
        v = QVBoxLayout(self)
        self.edit = QPlainTextEdit(meta.get("text", ""))
        self.edit.setPlaceholderText("הקלד טקסט כאן...")
        self.edit.setMinimumHeight(90)
        f = QFont(); f.setPointSize(14); self.edit.setFont(f)
        v.addWidget(self.edit)
        form = QFormLayout()
        self.font = QFontComboBox()
        self.font.setCurrentFont(QFont(meta.get("family", st.value("text/family", "Arial"))))
        self.bold = QCheckBox("מודגש"); self.bold.setChecked(meta.get("bold", False))
        self.italic = QCheckBox("נטוי"); self.italic.setChecked(meta.get("italic", False))
        bi = QHBoxLayout(); bi.addWidget(self.bold); bi.addWidget(self.italic); bi.addStretch()
        self.height = dspin(meta.get("height", float(st.value("text/height", 50))), 1, 5000)
        self.spacing = dspin(meta.get("spacing", 100), 20, 400, 0, " %", 5)
        self.line_spacing = dspin(meta.get("line_spacing", 1.25), 0.5, 5, 2, "", 0.05)
        self.align = QComboBox(); self.align.addItems(["ימין", "מרכז", "שמאל"])
        self.align.setCurrentIndex({"right": 0, "center": 1, "left": 2}[meta.get("align", "right")])
        self.weld = QCheckBox("איחוד אותיות חופפות (Weld)"); self.weld.setChecked(meta.get("weld", False))
        form.addRow("גופן:", self.font)
        form.addRow("", bi)
        form.addRow("גובה כולל:", self.height)
        form.addRow("ריווח אותיות:", self.spacing)
        form.addRow("ריווח שורות:", self.line_spacing)
        form.addRow("יישור:", self.align)
        form.addRow("", self.weld)
        v.addLayout(form)
        note = QLabel("הטקסט יומר לקווי מתאר לחיתוך, כך שאינו תלוי בגופנים המותקנים.")
        note.setStyleSheet("color:#666"); note.setWordWrap(True)
        v.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("אישור"); bb.button(QDialogButtonBox.Cancel).setText("ביטול")
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.resize(420, 420)

    def values(self):
        st = QSettings("PNC1100", "SignStudio")
        st.setValue("text/family", self.font.currentFont().family())
        st.setValue("text/height", self.height.value())
        return {
            "text": self.edit.toPlainText(), "family": self.font.currentFont().family(),
            "bold": self.bold.isChecked(), "italic": self.italic.isChecked(),
            "height": self.height.value(), "spacing": self.spacing.value(),
            "line_spacing": self.line_spacing.value(),
            "align": ["right", "center", "left"][self.align.currentIndex()], "weld": self.weld.isChecked(),
        }


class CommDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("הגדרות תקשורת לפלוטר")
        self.d = comm.load_comm_settings()
        v = QVBoxLayout(self)
        top = QFormLayout()
        self.type = QComboBox(); self.type.addItems(["RS-232 (סריאלי / USB-סריאלי)", "Parallel (מקבילי)", "קובץ בלבד"])
        self.type.setCurrentIndex({"serial": 0, "parallel": 1, "file": 2}.get(self.d["type"], 0))
        top.addRow("סוג חיבור:", self.type)
        v.addLayout(top)

        self.ser_box = QGroupBox("RS-232")
        f = QFormLayout(self.ser_box)
        self.port = QComboBox(); self.port.setEditable(True)
        refresh = QPushButton("רענן"); refresh.clicked.connect(self._fill_ports)
        ph = QHBoxLayout(); ph.addWidget(self.port, 1); ph.addWidget(refresh)
        f.addRow("COM Port:", ph)
        self.baud = QComboBox(); self.baud.addItems(["1200", "2400", "4800", "9600", "19200", "38400"])
        self.baud.setCurrentText(str(self.d["baud"]))
        self.bytesize = QComboBox(); self.bytesize.addItems(["7", "8"]); self.bytesize.setCurrentText(str(self.d["bytesize"]))
        self.parity = QComboBox(); self.parity.addItems(["None", "Even", "Odd"])
        self.parity.setCurrentIndex({"N": 0, "E": 1, "O": 2}[self.d["parity"]])
        self.stop = QComboBox(); self.stop.addItems(["1", "2"]); self.stop.setCurrentText(str(self.d["stopbits"]))
        self.flow = QComboBox(); self.flow.addItems(["חומרה (RTS/CTS)", "תוכנה (XON/XOFF)", "ללא"])
        self.flow.setCurrentIndex({"rtscts": 0, "xonxoff": 1, "none": 2}[self.d["flow"]])
        f.addRow("Baud Rate:", self.baud)
        f.addRow("Data Bits:", self.bytesize)
        f.addRow("Parity:", self.parity)
        f.addRow("Stop Bits:", self.stop)
        f.addRow("בקרת זרימה:", self.flow)
        v.addWidget(self.ser_box)

        self.par_box = QGroupBox("Parallel")
        g = QFormLayout(self.par_box)
        self.pmode_printer = QRadioButton("מדפסת / התקן Windows (מצב RAW)")
        self.pmode_port = QRadioButton("פורט ישיר (LPT)")
        (self.pmode_printer if self.d["parallel_mode"] == "printer" else self.pmode_port).setChecked(True)
        self.printer = QComboBox(); self.printer.setEditable(True)
        self.printer.addItems(comm.list_printers()); self.printer.setCurrentText(self.d["printer"])
        self.lpt = QLineEdit(self.d["lpt_path"])
        g.addRow(self.pmode_printer); g.addRow("התקן:", self.printer)
        g.addRow(self.pmode_port); g.addRow("פורט:", self.lpt)
        v.addWidget(self.par_box)

        self.log = QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumHeight(110)
        v.addWidget(QLabel("יומן תקשורת:")); v.addWidget(self.log)
        hb = QHBoxLayout()
        test = QPushButton("בדיקת תקשורת"); test.clicked.connect(self._test)
        hb.addWidget(test); hb.addStretch()
        v.addLayout(hb)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("שמירה"); bb.button(QDialogButtonBox.Cancel).setText("ביטול")
        bb.accepted.connect(self._save); bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.type.currentIndexChanged.connect(self._vis)
        self._fill_ports()
        self._vis()

    def _fill_ports(self):
        cur = self.port.currentText() or self.d["port"]
        self.port.clear()
        for dev, desc in comm.list_serial_ports():
            self.port.addItem(dev, dev)
            self.port.setItemData(self.port.count() - 1, desc, Qt.ToolTipRole)
        self.port.setCurrentText(cur)

    def _vis(self):
        i = self.type.currentIndex()
        self.ser_box.setVisible(i == 0); self.par_box.setVisible(i == 1)

    def values(self):
        return {
            "type": ["serial", "parallel", "file"][self.type.currentIndex()],
            "port": self.port.currentText().strip(), "baud": int(self.baud.currentText()),
            "bytesize": int(self.bytesize.currentText()), "parity": "NEO"[self.parity.currentIndex()],
            "stopbits": int(self.stop.currentText()), "flow": ["rtscts", "xonxoff", "none"][self.flow.currentIndex()],
            "printer": self.printer.currentText(), "lpt_path": self.lpt.text().strip() or "LPT1",
            "parallel_mode": "printer" if self.pmode_printer.isChecked() else "port",
            "chunk": self.d["chunk"], "timeout": self.d["timeout"],
        }

    def _test(self):
        try:
            comm.test_connection(self.values(), log=self.log.appendPlainText)
        except Exception as e:
            self.log.appendPlainText("שגיאה: " + str(e))

    def _save(self):
        comm.save_comm_settings(self.values())
        self.accept()


def load_cut_settings():
    st = QSettings("PNC1100", "SignStudio")
    s = CutSettings()
    for k, v in s.__dict__.items():
        val = st.value("cut/" + k, v)
        try:
            if isinstance(v, bool):
                val = val in (True, "true", "1", 1)
            elif isinstance(v, int):
                val = int(float(val))
            elif isinstance(v, float):
                val = float(val)
        except (TypeError, ValueError):
            val = v
        setattr(s, k, val)
    return s


def save_cut_settings(s):
    st = QSettings("PNC1100", "SignStudio")
    for k, v in s.__dict__.items():
        if k in ("material_width", "copies", "pen_test"):
            continue
        st.setValue("cut/" + k, v)


class CutDialog(QDialog):
    def __init__(self, parent, items, material_width, page_w):
        super().__init__(parent)
        self.setWindowTitle("שליחה לחיתוך")
        self.items = items
        self.page_w = page_w
        self.s = load_cut_settings()
        self.s.material_width = material_width
        self.job = None
        self.worker = None
        main = QHBoxLayout(self)

        left = QVBoxLayout()
        tabs = QTabWidget()
        # --- job tab
        w1 = QWidget(); f = QFormLayout(w1)
        self.mat = dspin(material_width, 10, 5000)
        self.ox = dspin(self.s.origin_x, -2000, 5000); self.oy = dspin(self.s.origin_y, -2000, 5000)
        self.copies = QSpinBox(); self.copies.setRange(1, 100); self.copies.setValue(1)
        self.gap = dspin(self.s.copy_gap, 0, 500)
        self.sort = QComboBox(); self.sort.addItems(["פנימי קודם (מומלץ לאותיות)", "הקרוב ביותר", "ללא מיון"])
        self.sort.setCurrentIndex({"inside": 0, "nearest": 1, "none": 2}.get(self.s.sort_mode, 0))
        self.only_sel = QCheckBox("חתוך רק את האובייקטים שנבחרו")
        f.addRow("רוחב חומר:", self.mat)
        f.addRow("היסט X:", self.ox); f.addRow("היסט Y:", self.oy)
        f.addRow("עותקים:", self.copies); f.addRow("מרווח בין עותקים:", self.gap)
        f.addRow("סדר חיתוך:", self.sort)
        f.addRow("", self.only_sel)
        tabs.addTab(w1, "עבודה")
        # --- blade tab
        w2 = QWidget(); g = QFormLayout(w2)
        self.send_speed = QCheckBox("שלח פקודת מהירות (VS)"); self.send_speed.setChecked(self.s.send_speed)
        self.speed = QSpinBox(); self.speed.setRange(1, 100); self.speed.setValue(self.s.speed); self.speed.setSuffix(" cm/s")
        self.send_force = QCheckBox("שלח פקודת לחץ (רק אם הפלוטר תומך)"); self.send_force.setChecked(self.s.send_force)
        self.force = QSpinBox(); self.force.setRange(1, 1000); self.force.setValue(self.s.force)
        self.force_cmd = QLineEdit(self.s.force_cmd)
        self.overcut = dspin(self.s.overcut, 0, 5, 2, " mm", 0.1)
        self.blade = dspin(self.s.blade_offset, 0, 2, 2, " mm", 0.05)
        self.pen = QCheckBox("מצב בדיקת עט (עט במקום סכין, מהירות נמוכה)")
        g.addRow(self.send_speed); g.addRow("מהירות:", self.speed)
        g.addRow(self.send_force); g.addRow("ערך לחץ:", self.force); g.addRow("תבנית פקודה:", self.force_cmd)
        g.addRow("חיתוך עודף (Overcut):", self.overcut)
        g.addRow("פיצוי סכין (Blade offset):", self.blade)
        g.addRow(self.pen)
        tabs.addTab(w2, "סכין ומהירות")
        # --- plotter tab
        w3 = QWidget(); h = QFormLayout(w3)
        self.lang = QComboBox(); self.lang.addItems(["CAMM-GL I", "HPGL"]); self.lang.setCurrentText(self.s.language)
        self.spm = dspin(self.s.steps_per_mm, 1, 1000, 2, " צעדים/מ\"מ")
        self.rotate = QCheckBox("סובב 90° (החלף צירים)"); self.rotate.setChecked(self.s.rotate)
        self.mirror = QCheckBox("שיקוף"); self.mirror.setChecked(self.s.mirror)
        self.end = QComboBox(); self.end.addItems(["קדם חומר לסוף העבודה", "חזור לנקודת אפס", "השאר במקום"])
        self.end.setCurrentIndex({"advance": 0, "home": 1, "stay": 2}.get(self.s.end_action, 0))
        h.addRow("שפת פקודות:", self.lang); h.addRow("רזולוציה:", self.spm)
        h.addRow(self.rotate); h.addRow(self.mirror); h.addRow("בסיום:", self.end)
        tabs.addTab(w3, "פלוטר")
        left.addWidget(tabs)

        self.info = QLabel(); self.info.setWordWrap(True)
        left.addWidget(self.info)
        self.progress = QProgressBar(); self.progress.setVisible(False)
        left.addWidget(self.progress)
        self.log = QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumHeight(80)
        left.addWidget(self.log)
        self.conn_label = QLabel()
        left.addWidget(self.conn_label)
        btns = QHBoxLayout()
        self.b_comm = QPushButton("הגדרות תקשורת..."); self.b_comm.clicked.connect(self._comm)
        self.b_frame = QPushButton("הצג מסגרת"); self.b_frame.setToolTip("הראש נע סביב גבולות העבודה בלי לחתוך")
        self.b_frame.clicked.connect(self._frame)
        self.b_file = QPushButton("שמור PLT..."); self.b_file.clicked.connect(self._save_file)
        self.b_send = QPushButton("שלח לחיתוך"); self.b_send.setDefault(True)
        self.b_send.setStyleSheet("font-weight:bold; padding:6px 14px")
        self.b_send.clicked.connect(self._send)
        self.b_close = QPushButton("סגור"); self.b_close.clicked.connect(self._close)
        for b in (self.b_comm, self.b_frame, self.b_file, self.b_send, self.b_close):
            btns.addWidget(b)
        left.addLayout(btns)
        main.addLayout(left, 0)

        self.pscene = QGraphicsScene()
        self.pview = QGraphicsView(self.pscene)
        self.pview.setLayoutDirection(Qt.LeftToRight)
        self.pview.setRenderHint(QPainter.Antialiasing)
        self.pview.setMinimumSize(520, 420)
        self.pview.setBackgroundBrush(QColor("#c9ccd1"))
        main.addWidget(self.pview, 1)

        for wdg in (self.mat, self.ox, self.oy, self.gap, self.overcut, self.blade, self.spm):
            wdg.valueChanged.connect(self._schedule)
        for wdg in (self.copies, self.speed, self.force):
            wdg.valueChanged.connect(self._schedule)
        for wdg in (self.sort, self.lang, self.end):
            wdg.currentIndexChanged.connect(self._schedule)
        for wdg in (self.send_speed, self.send_force, self.rotate, self.mirror, self.only_sel, self.pen):
            wdg.toggled.connect(self._schedule)
        self.force_cmd.textChanged.connect(self._schedule)
        self._timer = QTimer(self); self._timer.setSingleShot(True); self._timer.setInterval(200)
        self._timer.timeout.connect(self._rebuild)
        self.resize(1100, 640)
        self._update_conn()
        self._rebuild()

    def _schedule(self, *a):
        self._timer.start()

    def _read(self):
        s = self.s
        s.material_width = self.mat.value(); s.origin_x = self.ox.value(); s.origin_y = self.oy.value()
        s.copies = self.copies.value(); s.copy_gap = self.gap.value()
        s.sort_mode = ["inside", "nearest", "none"][self.sort.currentIndex()]
        s.send_speed = self.send_speed.isChecked(); s.speed = self.speed.value()
        s.send_force = self.send_force.isChecked(); s.force = self.force.value(); s.force_cmd = self.force_cmd.text()
        s.overcut = self.overcut.value(); s.blade_offset = self.blade.value()
        s.language = self.lang.currentText(); s.steps_per_mm = self.spm.value()
        s.rotate = self.rotate.isChecked(); s.mirror = self.mirror.isChecked()
        s.end_action = ["advance", "home", "stay"][self.end.currentIndex()]
        s.pen_test = self.pen.isChecked()
        return s

    def _items(self):
        if self.only_sel.isChecked():
            sel = [i for i in self.items if i.isSelected()]
            return sel
        return self.items

    def _rebuild(self):
        s = self._read()
        self.job = build_job(self._items(), s)
        self._draw_preview()
        j = self.job
        speed = (min(s.speed, 5) if s.pen_test else s.speed) if (s.send_speed or s.pen_test) else 10
        t = (j.cut_length / 10) / max(speed, 1) + (j.travel_length / 10) / max(speed * 2, 1)
        bb = j.bbox
        txt = (f"<b>אורך חיתוך:</b> {j.cut_length / 1000:.2f} מ'  |  <b>תנועה באוויר:</b> {j.travel_length / 1000:.2f} מ'<br>"
               f"<b>מידות העבודה:</b> {bb[2] - bb[0]:.1f} × {bb[3] - bb[1]:.1f} מ\"מ  |  <b>מסלולים:</b> {len(j.polylines)}<br>"
               f"<b>זמן משוער:</b> {int(t // 60)}:{int(t % 60):02d} דק'")
        if not j.polylines:
            txt += "<br><span style='color:#c62828'><b>אין מה לחתוך.</b></span>"
        elif not j.bounds_ok:
            txt += "<br><span style='color:#c62828'><b>אזהרה: העבודה חורגת מגבולות החומר!</b></span>"
        self.info.setText(txt)

    def _draw_preview(self):
        sc = self.pscene
        sc.clear()
        s = self.s
        j = self.job
        length = max(self.page_w, (j.bbox[2] + s.origin_x + 20) if j.polylines else 0)
        mat = QRectF(0, 0, length, s.material_width)
        sc.addRect(mat, QPen(QColor("#2e7d32"), 0), QBrush(QColor("white")))
        travel_pen = QPen(QColor("#e53935"), 0); travel_pen.setStyle(Qt.DashLine); travel_pen.setCosmetic(True)
        cut_pen = QPen(QColor("#0d47a1"), 0); cut_pen.setCosmetic(True); cut_pen.setWidthF(1.3)
        pos = QPointF(0, 0)
        for k, pl in enumerate(j.polylines):
            pts = [QPointF(x + s.origin_x, y + s.origin_y) for x, y in pl]
            sc.addLine(pos.x(), pos.y(), pts[0].x(), pts[0].y(), travel_pen)
            path = QPainterPath(pts[0])
            for p in pts[1:]:
                path.lineTo(p)
            sc.addPath(path, cut_pen)
            r = 1.2
            sc.addEllipse(pts[0].x() - r, pts[0].y() - r, 2 * r, 2 * r, QPen(Qt.NoPen), QBrush(QColor("#43a047")))
            pos = pts[-1]
        bounds = mat.adjusted(-20, -20, 20, 20)
        sc.setSceneRect(bounds)
        self.pview.fitInView(bounds, Qt.KeepAspectRatio)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, lambda: self.pview.fitInView(self.pscene.sceneRect(), Qt.KeepAspectRatio))

    def _update_conn(self):
        d = comm.load_comm_settings()
        self.conn_label.setText("חיבור: " + comm.describe(d))

    def _comm(self):
        if CommDialog(self).exec():
            self._update_conn()

    def _save_file(self):
        self._rebuild()
        fn, _ = QFileDialog.getSaveFileName(self, "שמירת קובץ PLT", "job.plt", "PLT (*.plt)")
        if fn:
            with open(fn, "wb") as f:
                f.write(self.job.commands.encode("ascii"))
            self.log.appendPlainText("נשמר: " + fn)

    def _frame(self):
        self._rebuild()
        if not self.job.polylines:
            return
        self._start_send(frame_commands(self.job.bbox, self.s).encode("ascii"), "מסגרת")

    def _send(self):
        self._rebuild()
        if not self.job.polylines:
            return
        if not self.job.bounds_ok:
            r = QMessageBox.warning(self, "חריגה מהחומר", "העבודה חורגת מגבולות החומר. לשלוח בכל זאת?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                return
        save_cut_settings(self.s)
        d = comm.load_comm_settings()
        if d["type"] == "file":
            self._save_file(); return
        self._start_send(self.job.commands.encode("ascii"), "חיתוך")

    def _start_send(self, data, label):
        d = comm.load_comm_settings()
        if d["type"] == "file":
            self.log.appendPlainText("מצב קובץ: השתמש בכפתור 'שמור PLT'"); return
        self.progress.setVisible(True); self.progress.setValue(0)
        self.b_send.setEnabled(False); self.b_frame.setEnabled(False)
        self.b_close.setText("עצור")
        self.log.appendPlainText(f"מתחיל שליחת {label} ({len(data)} בתים) דרך {comm.describe(d)}")
        self.worker = comm.SendWorker(d, data)
        self.worker.progress.connect(lambda a, b: (self.progress.setMaximum(b), self.progress.setValue(a)))
        self.worker.message.connect(self.log.appendPlainText)
        self.worker.done.connect(self._done)
        self.worker.start()

    def _done(self, ok, err):
        self.b_send.setEnabled(True); self.b_frame.setEnabled(True); self.b_close.setText("סגור")
        if ok:
            self.log.appendPlainText("הסתיים בהצלחה")
        else:
            self.log.appendPlainText("שגיאה: " + (err or "השליחה נכשלה"))
            if err:
                QMessageBox.critical(self, "שגיאת תקשורת", err)
        self.worker = None

    def _close(self):
        if self.worker is not None:
            self.worker.cancel(); return
        save_cut_settings(self._read())
        self.accept()

    def closeEvent(self, e):
        if self.worker is not None:
            self.worker.cancel(); self.worker.wait(3000)
        super().closeEvent(e)
