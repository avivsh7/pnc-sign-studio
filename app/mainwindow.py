"""Main window of PNC-1100 Sign Studio."""
import json
import math
import os
from PySide6.QtCore import Qt, QPointF, QRectF, QSettings, QSize, QMimeData, QTimer
from PySide6.QtGui import (QAction, QActionGroup, QIcon, QPixmap, QPainter, QPen, QColor, QKeySequence,
                           QPainterPath, QTransform, QFont, QBrush, QPolygonF)
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QGridLayout, QToolBar, QDockWidget, QFormLayout, QDoubleSpinBox, QLabel,
    QCheckBox, QPushButton, QHBoxLayout, QVBoxLayout, QListWidget, QListWidgetItem, QFileDialog,
    QMessageBox, QSpinBox, QApplication, QInputDialog, QToolButton, QGroupBox, QStatusBar)

from .canvas import DesignScene, DesignView, Ruler
from .model import (VectorItem, apply_scene_transform, scale_about, rotate_about, united_rect,
                    split_subpaths, smooth_polyline, bake_transform, list_to_path)
from .textoutline import text_to_path
from . import fileio, comm
from .dialogs import DocumentDialog, TextDialog, CommDialog, CutDialog

APP_NAME = "PNC-1100 Sign Studio"
MIME = "application/x-pnc-items"


def make_icon(kind, size=32):
    pm = QPixmap(size, size); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing); p.scale(size / 32, size / 32)
    pen = QPen(QColor("#263238"), 2.2); p.setPen(pen)
    if kind == "select":
        p.setBrush(QColor("#263238"))
        p.drawPolygon(QPolygonF([QPointF(9, 4), QPointF(9, 26), QPointF(14, 21), QPointF(18, 29),
                                 QPointF(21, 28), QPointF(17, 20), QPointF(24, 20)]))
    elif kind == "pan":
        p.drawLine(16, 4, 16, 28); p.drawLine(4, 16, 28, 16)
        for a, b in (((16, 4), (12, 8)), ((16, 4), (20, 8)), ((16, 28), (12, 24)), ((16, 28), (20, 24)),
                     ((4, 16), (8, 12)), ((4, 16), (8, 20)), ((28, 16), (24, 12)), ((28, 16), (24, 20))):
            p.drawLine(*a, *b)
    elif kind == "line":
        p.drawLine(5, 27, 27, 5)
    elif kind == "polyline":
        p.drawPolyline(QPolygonF([QPointF(4, 26), QPointF(11, 8), QPointF(19, 22), QPointF(28, 6)]))
    elif kind == "rect":
        p.drawRect(5, 8, 22, 16)
    elif kind == "ellipse":
        p.drawEllipse(4, 7, 24, 18)
    elif kind == "polygon":
        pts = [QPointF(16 + 12 * math.cos(-math.pi / 2 + i * math.pi / 3), 16 + 12 * math.sin(-math.pi / 2 + i * math.pi / 3)) for i in range(6)]
        p.drawPolygon(QPolygonF(pts))
    elif kind == "text":
        f = QFont("Arial"); f.setPixelSize(24); f.setBold(True); p.setFont(f)
        p.drawText(QRectF(0, 0, 32, 32), Qt.AlignCenter, "אT")
    elif kind == "cut":
        p.drawEllipse(5, 20, 7, 7); p.drawEllipse(5, 5, 7, 7)
        p.drawLine(11, 10, 28, 24); p.drawLine(11, 22, 28, 8)
    p.end()
    return QIcon(pm)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1400, 860)
        self.filename = None
        self.dirty = False
        self.history = []
        self.hpos = -1
        self._restoring = False

        self.scene = DesignScene()
        st = QSettings("PNC1100", "SignStudio")
        self.scene.set_page(float(st.value("doc/length", 1000)), float(st.value("doc/roll", 600)))
        self.view = DesignView(self.scene)

        central = QWidget(); central.setLayoutDirection(Qt.LeftToRight)
        g = QGridLayout(central); g.setContentsMargins(0, 0, 0, 0); g.setSpacing(0)
        corner = QLabel("mm"); corner.setAlignment(Qt.AlignCenter); corner.setFixedSize(22, 22)
        corner.setStyleSheet("background:#eceff1;color:#607d8b;font-size:9px")
        g.addWidget(corner, 0, 0)
        g.addWidget(Ruler(self.view, True), 0, 1)
        g.addWidget(Ruler(self.view, False), 1, 0)
        g.addWidget(self.view, 1, 1)
        self.setCentralWidget(central)

        self._build_actions()
        self._build_menus()
        self._build_toolbars()
        self._build_docks()
        self._build_status()

        self.view.itemCreated.connect(self._on_item_created)
        self.view.changed.connect(self._commit)
        self.view.textRequested.connect(self._text_at)
        self.view.toolFinished.connect(lambda: self._set_tool("select"))
        self.view.mouseMoved.connect(lambda x, y: self.pos_label.setText(f"X: {x:.1f} mm | Y: {y:.1f} mm"))
        self.view.zoomChanged.connect(lambda z: self.zoom_label.setText(f"זום {z * 100 / 3.78:.0f}%"))
        self.scene.selectionChanged.connect(self._sel_changed)

        self._commit(initial=True)
        QTimer.singleShot(0, self.view.fit_page)

    # ================================================================ actions
    def _act(self, text, slot, shortcut=None, icon=None, checkable=False, tip=None):
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        if icon:
            a.setIcon(icon)
        a.setCheckable(checkable)
        if tip:
            a.setToolTip(tip); a.setStatusTip(tip)
        if slot:
            a.triggered.connect(slot)
        return a

    def _build_actions(self):
        A = self._act
        self.a_new = A("חדש", self.new_doc, QKeySequence.New)
        self.a_open = A("פתח פרויקט...", self.open_project, QKeySequence.Open)
        self.a_save = A("שמור", self.save_project, QKeySequence.Save)
        self.a_saveas = A("שמור בשם...", self.save_project_as, "Ctrl+Shift+S")
        self.a_import = A("ייבוא (SVG / DXF / PLT)...", self.import_file, "Ctrl+I")
        self.a_exp_svg = A("ייצוא SVG...", lambda: self.export_file("svg"))
        self.a_exp_dxf = A("ייצוא DXF...", lambda: self.export_file("dxf"))
        self.a_exp_plt = A("ייצוא PLT...", lambda: self.export_file("plt"))
        self.a_exit = A("יציאה", self.close, "Alt+F4")

        self.a_undo = A("בטל", self.undo, QKeySequence.Undo)
        self.a_redo = A("בצע שוב", self.redo, QKeySequence.Redo)
        self.a_cut = A("גזור", self.cut_items, QKeySequence.Cut)
        self.a_copy = A("העתק", self.copy_items, QKeySequence.Copy)
        self.a_paste = A("הדבק", self.paste_items, QKeySequence.Paste)
        self.a_dup = A("שכפל", self.duplicate, "Ctrl+D")
        self.a_del = A("מחק", self.delete_items, QKeySequence.Delete)
        self.a_selall = A("בחר הכל", self.select_all, QKeySequence.SelectAll)

        self.a_zin = A("זום פנימה", lambda: self.view.zoom_by(1.25), "Ctrl+=")
        self.a_zout = A("זום החוצה", lambda: self.view.zoom_by(0.8), "Ctrl+-")
        self.a_fit = A("התאם לעמוד", self.view.fit_page, "F4")
        self.a_fitsel = A("התאם לבחירה", self.fit_selection, "F3")
        self.a_grid = A("הצג רשת", self.toggle_grid, checkable=True); self.a_grid.setChecked(True)
        self.a_snap = A("הצמדה לרשת", self.toggle_snap, "Ctrl+G", checkable=True)
        self.a_fill = A("הצג מילוי", self.toggle_fill, checkable=True); self.a_fill.setChecked(True)

        self.a_union = A("איחוד (Weld)", lambda: self.boolean("union"))
        self.a_sub = A("חיסור (העליון מהתחתון)", lambda: self.boolean("subtract"))
        self.a_inter = A("חיתוך משותף", lambda: self.boolean("intersect"))
        self.a_combine = A("שילוב לאובייקט אחד", self.combine, "Ctrl+L")
        self.a_break = A("פירוק לחלקים", self.break_apart, "Ctrl+K")
        self.a_smooth = A("החלקת קו שבור", self.smooth)
        self.a_rot_r = A("סובב 90° עם השעון", lambda: self.rotate_sel(90), "Ctrl+R")
        self.a_rot_l = A("סובב 90° נגד השעון", lambda: self.rotate_sel(-90), "Ctrl+Shift+R")
        self.a_rot_any = A("סיבוב בזווית...", self.rotate_custom)
        self.a_mir_h = A("שיקוף אופקי", lambda: self.mirror_sel(True), "Ctrl+M")
        self.a_mir_v = A("שיקוף אנכי", lambda: self.mirror_sel(False), "Ctrl+Shift+M")
        self.a_al_l = A("יישור לשמאל", lambda: self.align("l"))
        self.a_al_r = A("יישור לימין", lambda: self.align("r"))
        self.a_al_t = A("יישור למעלה", lambda: self.align("t"))
        self.a_al_b = A("יישור למטה", lambda: self.align("b"))
        self.a_al_ch = A("מרכוז אופקי", lambda: self.align("ch"))
        self.a_al_cv = A("מרכוז אנכי", lambda: self.align("cv"))
        self.a_center_page = A("מרכוז בעמוד", self.center_on_page)
        self.a_to_origin = A("הזז לפינת החומר", self.move_to_origin)
        self.a_front = A("הבא לחזית", lambda: self.zorder("front"), "Ctrl+Shift+]")
        self.a_back = A("שלח לרקע", lambda: self.zorder("back"), "Ctrl+Shift+[")
        self.a_lock = A("נעל / שחרר", self.toggle_lock)
        self.a_hide = A("הסתר", self.hide_sel)
        self.a_showall = A("הצג הכל", self.show_all)
        self.a_edit_text = A("ערוך טקסט...", lambda: self._text_at(float("nan"), float("nan")), "F2")
        self.a_frame = A("מסגרת חיתוך סביב הבחירה", self.weed_frame)

        self.a_sendcut = A("שלח לחיתוך...", self.send_to_cut, "Ctrl+P", icon=make_icon("cut"))
        self.a_comm = A("הגדרות תקשורת...", self.comm_settings)
        self.a_doc = A("הגדרות מסמך וחומר...", self.doc_settings)
        self.a_about = A("אודות", self.about)

        self.tool_group = QActionGroup(self)
        self.tool_actions = {}
        tools = [("select", "בחירה", "V"), ("line", "קו", "L"), ("polyline", "קו שבור", "P"),
                 ("rect", "מלבן", "R"), ("ellipse", "אליפסה", "E"), ("polygon", "מצולע", "G"),
                 ("text", "טקסט", "T"), ("pan", "הזזת תצוגה", "H")]
        for key, label, sc in tools:
            a = QAction(make_icon(key), label, self)
            a.setCheckable(True); a.setShortcut(sc); a.setToolTip(f"{label} ({sc})")
            a.triggered.connect(lambda _=False, k=key: self._set_tool(k))
            self.tool_group.addAction(a)
            self.tool_actions[key] = a
        self.tool_actions["select"].setChecked(True)

    def _build_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("קובץ")
        for a in (self.a_new, self.a_open, self.a_save, self.a_saveas, None, self.a_import, self.a_exp_svg,
                  self.a_exp_dxf, self.a_exp_plt, None, self.a_exit):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("עריכה")
        for a in (self.a_undo, self.a_redo, None, self.a_cut, self.a_copy, self.a_paste, self.a_dup, self.a_del,
                  None, self.a_selall):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("תצוגה")
        for a in (self.a_zin, self.a_zout, self.a_fit, self.a_fitsel, None, self.a_grid, self.a_snap, self.a_fill):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("אובייקטים")
        m.addAction(self.a_edit_text); m.addSeparator()
        sh = m.addMenu("פעולות צורה")
        for a in (self.a_union, self.a_sub, self.a_inter, None, self.a_combine, self.a_break, self.a_smooth):
            sh.addSeparator() if a is None else sh.addAction(a)
        tr = m.addMenu("סיבוב ושיקוף")
        for a in (self.a_rot_r, self.a_rot_l, self.a_rot_any, None, self.a_mir_h, self.a_mir_v):
            tr.addSeparator() if a is None else tr.addAction(a)
        al = m.addMenu("יישור")
        for a in (self.a_al_r, self.a_al_l, self.a_al_t, self.a_al_b, self.a_al_ch, self.a_al_cv, None,
                  self.a_center_page, self.a_to_origin):
            al.addSeparator() if a is None else al.addAction(a)
        m.addSeparator()
        for a in (self.a_front, self.a_back, None, self.a_lock, self.a_hide, self.a_showall):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("חיתוך")
        for a in (self.a_sendcut, None, self.a_frame, None, self.a_comm):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("הגדרות")
        m.addAction(self.a_doc); m.addAction(self.a_comm); m.addSeparator(); m.addAction(self.a_about)

    def _build_toolbars(self):
        tb = QToolBar("כלים"); tb.setObjectName("tools")
        tb.setIconSize(QSize(26, 26)); tb.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        tb.setMovable(False)
        for a in self.tool_actions.values():
            tb.addAction(a)
        self.addToolBar(Qt.RightToolBarArea, tb)

        top = QToolBar("פקודות"); top.setObjectName("commands"); top.setMovable(False)
        for a in (self.a_new, self.a_open, self.a_save, None, self.a_import, None, self.a_undo, self.a_redo,
                  None, self.a_union, self.a_combine, self.a_break, None, self.a_mir_h, self.a_rot_r, None):
            top.addSeparator() if a is None else top.addAction(a)
        top.addWidget(QLabel(" צלעות: "))
        self.sides = QSpinBox(); self.sides.setRange(3, 40); self.sides.setValue(6)
        self.sides.valueChanged.connect(lambda v: setattr(self.view, "polygon_sides", v))
        top.addWidget(self.sides)
        self.star = QCheckBox("כוכב"); self.star.toggled.connect(lambda v: setattr(self.view, "polygon_star", v))
        top.addWidget(self.star)
        top.addSeparator()
        top.addAction(self.a_snap)
        top.addSeparator()
        cutbtn = QToolButton(); cutbtn.setDefaultAction(self.a_sendcut)
        cutbtn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        cutbtn.setStyleSheet("QToolButton{font-weight:bold;padding:3px 10px}")
        top.addWidget(cutbtn)
        self.addToolBar(Qt.TopToolBarArea, top)

    def _build_docks(self):
        # properties
        d = QDockWidget("מאפיינים", self); d.setObjectName("props")
        d.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        w = QWidget(); v = QVBoxLayout(w)
        box = QGroupBox("מיקום ומידות"); f = QFormLayout(box)

        def sp(lo=-100000, hi=100000):
            s = QDoubleSpinBox(); s.setRange(lo, hi); s.setDecimals(2); s.setSuffix(" mm"); s.setKeyboardTracking(False)
            return s
        self.p_x, self.p_y, self.p_w, self.p_h = sp(), sp(), sp(0.01), sp(0.01)
        self.p_lock = QCheckBox("שמור פרופורציות"); self.p_lock.setChecked(True)
        f.addRow("מיקום X:", self.p_x); f.addRow("מיקום Y:", self.p_y)
        f.addRow("רוחב:", self.p_w); f.addRow("גובה:", self.p_h); f.addRow("", self.p_lock)
        for s in (self.p_x, self.p_y, self.p_w, self.p_h):
            s.valueChanged.connect(self._prop_edited)
        v.addWidget(box)
        box2 = QGroupBox("סיבוב ושיקוף"); h = QFormLayout(box2)
        self.p_rot = QDoubleSpinBox(); self.p_rot.setRange(-360, 360); self.p_rot.setSuffix("°"); self.p_rot.setDecimals(1)
        rb = QPushButton("סובב"); rb.clicked.connect(lambda: self.rotate_sel(self.p_rot.value()))
        rr = QHBoxLayout(); rr.addWidget(self.p_rot); rr.addWidget(rb)
        h.addRow("זווית:", rr)
        mh = QPushButton("שיקוף אופקי"); mh.clicked.connect(lambda: self.mirror_sel(True))
        mv = QPushButton("שיקוף אנכי"); mv.clicked.connect(lambda: self.mirror_sel(False))
        mm = QHBoxLayout(); mm.addWidget(mh); mm.addWidget(mv)
        h.addRow(mm)
        v.addWidget(box2)
        self.p_info = QLabel("לא נבחר אובייקט"); self.p_info.setWordWrap(True); self.p_info.setStyleSheet("color:#555")
        v.addWidget(self.p_info)
        self.p_text_btn = QPushButton("ערוך טקסט..."); self.p_text_btn.clicked.connect(lambda: self._text_at(float("nan"), float("nan")))
        v.addWidget(self.p_text_btn)
        v.addStretch()
        d.setWidget(w)
        self.addDockWidget(Qt.LeftDockWidgetArea, d)
        self.props_dock = d

        # objects / layers
        d2 = QDockWidget("אובייקטים ושכבות", self); d2.setObjectName("objects")
        d2.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        w2 = QWidget(); v2 = QVBoxLayout(w2)
        self.obj_list = QListWidget(); self.obj_list.setSelectionMode(QListWidget.ExtendedSelection)
        self.obj_list.itemSelectionChanged.connect(self._list_sel_changed)
        self.obj_list.itemChanged.connect(self._list_item_changed)
        self.obj_list.itemDoubleClicked.connect(self._rename_item)
        v2.addWidget(self.obj_list)
        hb = QHBoxLayout()
        for txt, fn in (("▲", lambda: self.zorder("up")), ("▼", lambda: self.zorder("down")),
                        ("🔒", self.toggle_lock), ("הצג הכל", self.show_all)):
            b = QPushButton(txt); b.clicked.connect(fn); hb.addWidget(b)
        v2.addLayout(hb)
        hint = QLabel("סימון V = גלוי. לחיצה כפולה לשינוי שם."); hint.setStyleSheet("color:#777;font-size:11px")
        v2.addWidget(hint)
        d2.setWidget(w2)
        self.addDockWidget(Qt.LeftDockWidgetArea, d2)
        self._sel_changed()

    def _build_status(self):
        sb = QStatusBar(); self.setStatusBar(sb)
        self.state_label = QLabel("מוכן לעבודה")
        self.pos_label = QLabel("X: 0 mm | Y: 0 mm")
        self.zoom_label = QLabel("זום 100%")
        self.size_label = QLabel()
        self.conn_label = QLabel()
        sb.addWidget(self.state_label, 1)
        for w in (self.size_label, self.pos_label, self.zoom_label, self.conn_label):
            sb.addPermanentWidget(w)
        self._update_status()

    def _update_status(self):
        self.size_label.setText(f"חומר: {self.scene.page_h:g} מ\"מ | אורך: {self.scene.page_w:g} מ\"מ")
        self.conn_label.setText("תקשורת: " + comm.describe(comm.load_comm_settings()))

    # ================================================================ helpers
    def items(self):
        return self.scene.vector_items()

    def selected(self):
        return [i for i in self.scene.selectedItems() if isinstance(i, VectorItem)]

    def selected_unlocked(self):
        return [i for i in self.selected() if not i.locked]

    def _set_tool(self, k):
        self.view.set_tool(k)
        self.tool_actions[k].setChecked(True)
        hints = {"select": "בחירה: גרור להזזה, ידיות לשינוי גודל (Shift = חופשי), עיגול כתום לסיבוב",
                 "line": "קו: גרור מנקודה לנקודה (Shift = זוויות של 45°)",
                 "polyline": "קו שבור: לחיצה לכל נקודה, לחיצה כפולה / Enter לסיום, לחיצה בנקודת ההתחלה לסגירה",
                 "rect": "מלבן: גרור (Shift = ריבוע)", "ellipse": "אליפסה: גרור (Shift = עיגול)",
                 "polygon": "מצולע: גרור מהמרכז החוצה. מספר צלעות בסרגל העליון",
                 "text": "טקסט: לחץ על משטח העבודה במקום הרצוי", "pan": "הזזת תצוגה: גרור (או גלגלת אמצעית בכל כלי)"}
        self.state_label.setText(hints.get(k, ""))

    def _add_items(self, items, select=True):
        z = max([i.zValue() for i in self.items()] or [0])
        if select:
            self.scene.clearSelection()
        for it in items:
            z += 1
            it.setZValue(z)
            self.scene.addItem(it)
            if select:
                it.setSelected(True)
        self._commit()

    def _on_item_created(self, item):
        self._add_items([item])
        self._set_tool("select") if item.kind in ("text",) else None

    # ================================================================ undo
    def _snapshot(self):
        return json.dumps({"page": [self.scene.page_w, self.scene.page_h],
                           "items": [i.to_dict() for i in self.items()]}, ensure_ascii=False)

    def _commit(self, initial=False):
        if self._restoring:
            return
        snap = self._snapshot()
        if self.hpos >= 0 and self.history[self.hpos] == snap:
            self._refresh_list(); self._sel_changed()
            return
        self.history = self.history[:self.hpos + 1]
        self.history.append(snap)
        if len(self.history) > 200:
            self.history.pop(0)
        self.hpos = len(self.history) - 1
        if not initial:
            self.dirty = True
        self._refresh_list(); self._sel_changed(); self._update_title()

    def _restore(self, snap):
        self._restoring = True
        try:
            d = json.loads(snap)
            sel_names = {i.name for i in self.selected()}
            for it in self.items():
                self.scene.removeItem(it)
            self.scene.set_page(*d["page"])
            for z, x in enumerate(d["items"]):
                it = VectorItem.from_dict(x); it.setZValue(z + 1)
                self.scene.addItem(it)
                if it.name in sel_names:
                    it.setSelected(True)
        finally:
            self._restoring = False
        self.dirty = True
        self._refresh_list(); self._sel_changed(); self._update_status(); self._update_title()

    def undo(self):
        if self.hpos > 0:
            self.hpos -= 1; self._restore(self.history[self.hpos])

    def redo(self):
        if self.hpos < len(self.history) - 1:
            self.hpos += 1; self._restore(self.history[self.hpos])

    # ================================================================ list & properties
    def _refresh_list(self):
        self.obj_list.blockSignals(True)
        self.obj_list.clear()
        for it in reversed(self.items()):
            li = QListWidgetItem(("🔒 " if it.locked else "") + it.name)
            li.setFlags(li.flags() | Qt.ItemIsUserCheckable)
            li.setCheckState(Qt.Checked if it.isVisible() else Qt.Unchecked)
            li.setData(Qt.UserRole, id(it))
            self.obj_list.addItem(li)
            li.setSelected(it.isSelected())
        self.obj_list.blockSignals(False)

    def _item_by_id(self, i):
        for it in self.items():
            if id(it) == i:
                return it

    def _list_sel_changed(self):
        ids = {li.data(Qt.UserRole) for li in self.obj_list.selectedItems()}
        self.scene.blockSignals(True)
        for it in self.items():
            it.setSelected(id(it) in ids and it.isVisible())
        self.scene.blockSignals(False)
        self._sel_changed(update_list=False)
        self.view.viewport().update()

    def _list_item_changed(self, li):
        it = self._item_by_id(li.data(Qt.UserRole))
        if it:
            vis = li.checkState() == Qt.Checked
            if vis != it.isVisible():
                it.setVisible(vis)
                if not vis:
                    it.setSelected(False)
                self._commit()

    def _rename_item(self, li):
        it = self._item_by_id(li.data(Qt.UserRole))
        if it:
            name, ok = QInputDialog.getText(self, "שינוי שם", "שם האובייקט:", text=it.name)
            if ok and name.strip():
                it.name = name.strip(); self._commit()

    def _sel_changed(self, update_list=True):
        if not hasattr(self, "p_x"):
            return
        try:
            sel = self.selected()
        except RuntimeError:  # scene already destroyed during shutdown
            return
        en = bool(sel)
        for s in (self.p_x, self.p_y, self.p_w, self.p_h):
            s.blockSignals(True); s.setEnabled(en)
        if sel:
            r = united_rect(sel)
            self.p_x.setValue(r.left()); self.p_y.setValue(r.top())
            self.p_w.setValue(r.width()); self.p_h.setValue(r.height())
            if len(sel) == 1:
                it = sel[0]
                extra = f"{it.name}"
                if it.kind == "text":
                    extra += f"<br>טקסט: {it.meta.get('text', '')[:40]}"
                extra += "<br>" + ("צורה סגורה" if it.closed else "קו פתוח")
                if it.locked:
                    extra += " (נעול)"
                self.p_info.setText(extra)
            else:
                self.p_info.setText(f"נבחרו {len(sel)} אובייקטים")
        else:
            for s in (self.p_x, self.p_y, self.p_w, self.p_h):
                s.setValue(0)
            self.p_info.setText("לא נבחר אובייקט")
        for s in (self.p_x, self.p_y, self.p_w, self.p_h):
            s.blockSignals(False)
        self.p_text_btn.setVisible(len(sel) == 1 and sel[0].kind == "text")
        if update_list:
            self.obj_list.blockSignals(True)
            ids = {id(i) for i in sel}
            for k in range(self.obj_list.count()):
                li = self.obj_list.item(k)
                li.setSelected(li.data(Qt.UserRole) in ids)
            self.obj_list.blockSignals(False)
        if sel:
            r = united_rect(sel)
            self.state_label.setText(f"נבחרו {len(sel)} | {r.width():.1f} × {r.height():.1f} מ\"מ")

    def _prop_edited(self):
        sel = self.selected_unlocked()
        if not sel:
            return
        r = united_rect(sel)
        sender = self.sender()
        nx, ny, nw, nh = self.p_x.value(), self.p_y.value(), self.p_w.value(), self.p_h.value()
        if self.p_lock.isChecked() and r.width() > 0 and r.height() > 0:
            if sender is self.p_w:
                nh = r.height() * nw / r.width()
            elif sender is self.p_h:
                nw = r.width() * nh / r.height()
        sx = nw / r.width() if r.width() > 1e-9 else 1
        sy = nh / r.height() if r.height() > 1e-9 else 1
        m = scale_about(sx, sy, r.left(), r.top()) * QTransform.fromTranslate(nx - r.left(), ny - r.top())
        apply_scene_transform(sel, m)
        self._commit()
        self.view.viewport().update()

    # ================================================================ document / file
    def _update_title(self):
        name = os.path.basename(self.filename) if self.filename else "ללא שם"
        self.setWindowTitle(f"{'*' if self.dirty else ''}{name} - {APP_NAME}")

    def _maybe_save(self):
        if not self.dirty or not self.items():
            return True
        r = QMessageBox.question(self, APP_NAME, "לשמור את השינויים?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save_project()
        return r == QMessageBox.Discard

    def new_doc(self):
        if not self._maybe_save():
            return
        dlg = DocumentDialog(self, self.scene.page_w, self.scene.page_h, self.scene.grid)
        dlg.setWindowTitle("מסמך חדש")
        if not dlg.exec():
            return
        for it in self.items():
            self.scene.removeItem(it)
        self._apply_doc(dlg)
        self.filename = None
        self.history = []; self.hpos = -1
        self._commit(initial=True); self.dirty = False; self._update_title()
        self.view.fit_page()

    def _apply_doc(self, dlg):
        self.scene.set_page(dlg.length.value(), dlg.roll.value())
        self.scene.grid = dlg.grid.value()
        st = QSettings("PNC1100", "SignStudio")
        st.setValue("doc/roll", dlg.roll.value()); st.setValue("doc/length", dlg.length.value())
        self._update_status()

    def doc_settings(self):
        dlg = DocumentDialog(self, self.scene.page_w, self.scene.page_h, self.scene.grid)
        if dlg.exec():
            self._apply_doc(dlg)
            self._commit()
            self.view.fit_page()

    def open_project(self, filename=None):
        if not self._maybe_save():
            return
        if not filename:
            filename, _ = QFileDialog.getOpenFileName(self, "פתיחת פרויקט", self._last_dir(),
                                                      "פרויקט PNC (*.pnc);;כל הקבצים (*)")
        if not filename:
            return
        try:
            doc, items = fileio.load_project(filename)
        except Exception as e:
            QMessageBox.critical(self, "שגיאה", f"לא ניתן לפתוח את הקובץ:\n{e}"); return
        for it in self.items():
            self.scene.removeItem(it)
        self.scene.set_page(doc.get("length", self.scene.page_w), doc.get("roll", self.scene.page_h))
        self.scene.grid = doc.get("grid", self.scene.grid)
        for z, it in enumerate(items):
            it.setZValue(z + 1); self.scene.addItem(it)
        self.filename = filename
        self._remember_dir(filename)
        self.history = []; self.hpos = -1
        self._commit(initial=True); self.dirty = False
        self._update_title(); self._update_status(); self.view.fit_page()

    def save_project(self):
        if not self.filename:
            return self.save_project_as()
        try:
            fileio.save_project(self.filename, {"length": self.scene.page_w, "roll": self.scene.page_h,
                                                "grid": self.scene.grid}, self.items())
        except Exception as e:
            QMessageBox.critical(self, "שגיאה", f"השמירה נכשלה:\n{e}"); return False
        self.dirty = False; self._update_title()
        self.statusBar().showMessage("נשמר", 3000)
        return True

    def save_project_as(self):
        fn, _ = QFileDialog.getSaveFileName(self, "שמירת פרויקט", os.path.join(self._last_dir(), "עבודה.pnc"),
                                            "פרויקט PNC (*.pnc)")
        if not fn:
            return False
        if not fn.lower().endswith(".pnc"):
            fn += ".pnc"
        self.filename = fn
        self._remember_dir(fn)
        return self.save_project()

    def _last_dir(self):
        return QSettings("PNC1100", "SignStudio").value("lastdir", os.path.expanduser("~"))

    def _remember_dir(self, fn):
        QSettings("PNC1100", "SignStudio").setValue("lastdir", os.path.dirname(fn))

    def import_file(self, filename=None):
        if not filename:
            filename, _ = QFileDialog.getOpenFileName(
                self, "ייבוא קובץ", self._last_dir(),
                "קבצים נתמכים (*.svg *.dxf *.plt *.hpgl *.hpg);;SVG (*.svg);;DXF (*.dxf);;PLT (*.plt *.hpgl *.hpg)")
        if not filename:
            return
        self._remember_dir(filename)
        ext = os.path.splitext(filename)[1].lower()
        try:
            if ext == ".svg":
                paths = fileio.import_svg(filename)
            elif ext == ".dxf":
                paths = fileio.import_dxf(filename)
            else:
                paths = fileio.import_plt(filename)
        except Exception as e:
            QMessageBox.critical(self, "שגיאת ייבוא", f"לא ניתן לייבא את הקובץ:\n{e}"); return
        if not paths:
            QMessageBox.information(self, "ייבוא", "לא נמצאו צורות וקטוריות בקובץ."); return
        paths = fileio.normalize_import(paths)
        combined = QPainterPath()
        for p in paths:
            combined.addPath(p)
        base = os.path.splitext(os.path.basename(filename))[0]
        if len(paths) > 1 and QMessageBox.question(
                self, "ייבוא", f"נמצאו {len(paths)} צורות. לייבא כאובייקט אחד?\n(לא = כל צורה כאובייקט נפרד)",
                QMessageBox.Yes | QMessageBox.No) == QMessageBox.No:
            items = [VectorItem(p, "path") for p in paths]
        else:
            items = [VectorItem(combined, "path", name=base)]
        for it in items:
            it.setTransform(QTransform.fromTranslate(10, 10))
        self._add_items(items)
        r = united_rect(items)
        self.statusBar().showMessage(f"יובא: {r.width():.1f} × {r.height():.1f} מ\"מ", 5000)
        self.view.fit_page()

    def export_file(self, kind):
        items = [i for i in self.items() if i.isVisible()]
        if not items:
            QMessageBox.information(self, "ייצוא", "אין אובייקטים לייצוא."); return
        filt = {"svg": "SVG (*.svg)", "dxf": "DXF (*.dxf)", "plt": "PLT (*.plt)"}[kind]
        fn, _ = QFileDialog.getSaveFileName(self, "ייצוא", os.path.join(self._last_dir(), "עבודה." + kind), filt)
        if not fn:
            return
        if not fn.lower().endswith("." + kind):
            fn += "." + kind
        try:
            if kind == "svg":
                fileio.export_svg(fn, items, self.scene.page_w, self.scene.page_h)
            elif kind == "dxf":
                fileio.export_dxf(fn, items, self.scene.page_h)
            else:
                from .dialogs import load_cut_settings
                from .cutting import build_job
                s = load_cut_settings(); s.material_width = self.scene.page_h
                fileio.export_plt(fn, build_job(items, s).commands)
        except Exception as e:
            QMessageBox.critical(self, "שגיאה", f"הייצוא נכשל:\n{e}"); return
        self.statusBar().showMessage("יוצא: " + fn, 5000)

    # ================================================================ edit
    def copy_items(self):
        sel = self.selected()
        if not sel:
            return
        md = QMimeData()
        md.setData(MIME, json.dumps([i.to_dict() for i in sel], ensure_ascii=False).encode("utf-8"))
        QApplication.clipboard().setMimeData(md)

    def cut_items(self):
        self.copy_items(); self.delete_items()

    def paste_items(self):
        md = QApplication.clipboard().mimeData()
        if not md or not md.hasFormat(MIME):
            return
        data = json.loads(bytes(md.data(MIME)).decode("utf-8"))
        items = []
        for d in data:
            it = VectorItem.from_dict(d); it.name = it.name + " (עותק)"
            it.setTransform(it.transform() * QTransform.fromTranslate(5, 5))
            items.append(it)
        self._add_items(items)

    def duplicate(self):
        sel = self.selected()
        if not sel:
            return
        items = []
        for s in sel:
            it = VectorItem.from_dict(s.to_dict()); it.name = s.name + " (עותק)"
            it.setTransform(it.transform() * QTransform.fromTranslate(5, 5))
            items.append(it)
        self._add_items(items)

    def delete_items(self):
        sel = self.selected_unlocked()
        for it in sel:
            self.scene.removeItem(it)
        if sel:
            self._commit()

    def select_all(self):
        self._set_tool("select")
        for it in self.items():
            if it.isVisible():
                it.setSelected(True)

    # ================================================================ view
    def fit_selection(self):
        sel = self.selected()
        if sel:
            self.view.fit_rect(united_rect(sel))

    def toggle_grid(self, v):
        self.scene.show_grid = v; self.scene.update()

    def toggle_snap(self, v):
        self.scene.snap = v

    def toggle_fill(self, v):
        VectorItem.show_fill = v; self.scene.update()

    # ================================================================ object ops
    def _need(self, n=1, msg=None):
        sel = self.selected_unlocked()
        if len(sel) < n:
            QMessageBox.information(self, APP_NAME, msg or f"יש לבחור לפחות {n} אובייקטים.")
            return None
        return sel

    def boolean(self, op):
        sel = self._need(2, "יש לבחור לפחות 2 אובייקטים.")
        if not sel:
            return
        sel.sort(key=lambda i: i.zValue())
        if op == "subtract":
            base = sel[0].scene_path()
            for it in sel[1:]:
                base = base.subtracted(it.scene_path())
            res = base
        else:
            res = sel[0].scene_path()
            for it in sel[1:]:
                res = res.united(it.scene_path()) if op == "union" else res.intersected(it.scene_path())
        res = res.simplified()
        if res.isEmpty():
            QMessageBox.information(self, APP_NAME, "התוצאה ריקה."); return
        for it in sel:
            self.scene.removeItem(it)
        self._add_items([VectorItem(res, "path", name={"union": "איחוד", "subtract": "חיסור", "intersect": "חיתוך"}[op])])

    def combine(self):
        sel = self._need(2)
        if not sel:
            return
        sel.sort(key=lambda i: i.zValue())
        p = QPainterPath(); p.setFillRule(Qt.OddEvenFill)
        for it in sel:
            p.addPath(it.scene_path())
            self.scene.removeItem(it)
        self._add_items([VectorItem(p, "path", name="משולב")])

    def break_apart(self):
        sel = self._need(1)
        if not sel:
            return
        new = []
        for it in sel:
            subs = split_subpaths(it.scene_path())
            if len(subs) <= 1:
                continue
            self.scene.removeItem(it)
            new += [VectorItem(s, "path") for s in subs]
        if new:
            self._add_items(new)

    def smooth(self):
        sel = self._need(1)
        if not sel:
            return
        new = []
        for it in sel:
            subs = split_subpaths(it.scene_path())
            p = QPainterPath()
            for s in subs:
                pts = [QPointF(s.elementAt(k).x, s.elementAt(k).y) for k in range(s.elementCount())
                       if not s.elementAt(k).isCurveTo()]
                closed = len(pts) > 2 and (pts[0] - pts[-1]).manhattanLength() < 0.01
                if closed:
                    pts = pts[:-1]
                p.addPath(smooth_polyline(pts, closed))
            self.scene.removeItem(it)
            new.append(VectorItem(p, "path", name=it.name))
        self._add_items(new)

    def rotate_sel(self, deg):
        sel = self.selected_unlocked()
        if not sel or not deg:
            return
        c = united_rect(sel).center()
        apply_scene_transform(sel, rotate_about(deg, c.x(), c.y()))
        self._commit(); self.view.viewport().update()

    def rotate_custom(self):
        v, ok = QInputDialog.getDouble(self, "סיבוב", "זווית (מעלות, חיובי = עם השעון):", 45, -360, 360, 1)
        if ok:
            self.rotate_sel(v)

    def mirror_sel(self, horizontal):
        sel = self.selected_unlocked()
        if not sel:
            return
        c = united_rect(sel).center()
        apply_scene_transform(sel, scale_about(-1 if horizontal else 1, 1 if horizontal else -1, c.x(), c.y()))
        self._commit(); self.view.viewport().update()

    def align(self, mode):
        sel = self.selected_unlocked()
        if len(sel) < 2:
            if len(sel) == 1:
                ref = QRectF(0, 0, self.scene.page_w, self.scene.page_h)
            else:
                return
        else:
            ref = united_rect(sel)
        for it in sel:
            r = it.sceneBoundingRect()
            dx = dy = 0
            if mode == "l": dx = ref.left() - r.left()
            elif mode == "r": dx = ref.right() - r.right()
            elif mode == "t": dy = ref.top() - r.top()
            elif mode == "b": dy = ref.bottom() - r.bottom()
            elif mode == "ch": dx = ref.center().x() - r.center().x()
            elif mode == "cv": dy = ref.center().y() - r.center().y()
            it.moveBy(dx, dy)
        self._commit(); self.view.viewport().update()

    def center_on_page(self):
        sel = self.selected_unlocked()
        if not sel:
            return
        r = united_rect(sel)
        dx = self.scene.page_w / 2 - r.center().x(); dy = self.scene.page_h / 2 - r.center().y()
        for it in sel:
            it.moveBy(dx, dy)
        self._commit(); self.view.viewport().update()

    def move_to_origin(self):
        sel = self.selected_unlocked()
        if not sel:
            return
        r = united_rect(sel)
        for it in sel:
            it.moveBy(-r.left(), -r.top())
        self._commit(); self.view.viewport().update()

    def zorder(self, mode):
        items = self.items()
        sel = [i for i in self.selected()]
        if not sel:
            return
        rest = [i for i in items if i not in sel]
        if mode == "front":
            order = rest + sel
        elif mode == "back":
            order = sel + rest
        else:
            order = list(items)
            idxs = [order.index(s) for s in sel]
            if mode == "up":
                for i in sorted(idxs, reverse=True):
                    if i + 1 < len(order) and order[i + 1] not in sel:
                        order[i], order[i + 1] = order[i + 1], order[i]
            else:
                for i in sorted(idxs):
                    if i - 1 >= 0 and order[i - 1] not in sel:
                        order[i], order[i - 1] = order[i - 1], order[i]
        for z, it in enumerate(order):
            it.setZValue(z + 1)
        self._commit()

    def toggle_lock(self):
        sel = self.selected()
        if not sel:
            return
        v = not all(i.locked for i in sel)
        for it in sel:
            it.set_locked(v)
        self._commit(); self.view.viewport().update()

    def hide_sel(self):
        for it in self.selected():
            it.setSelected(False); it.setVisible(False)
        self._commit()

    def show_all(self):
        for it in self.items():
            it.setVisible(True)
        self._commit()

    def weed_frame(self):
        sel = self.selected()
        items = sel or [i for i in self.items() if i.isVisible()]
        if not items:
            return
        m, ok = QInputDialog.getDouble(self, "מסגרת חיתוך", "מרווח סביב העבודה (מ\"מ):", 5, 0, 200, 1)
        if not ok:
            return
        r = united_rect(items).adjusted(-m, -m, m, m)
        from .model import rect_path
        it = VectorItem(rect_path(r.width(), r.height()), "rect", name="מסגרת קילוף")
        it.setTransform(QTransform.fromTranslate(r.left(), r.top()))
        self._add_items([it])

    # ================================================================ text
    def _text_at(self, x, y):
        if math.isnan(x):
            sel = self.selected()
            if len(sel) != 1 or sel[0].kind != "text":
                return
            it = sel[0]
            dlg = TextDialog(self, it.meta)
            if not dlg.exec():
                return
            meta = dlg.values()
            if not meta["text"].strip():
                return
            r = it.sceneBoundingRect()
            path = self._make_text(meta)
            if path is None:
                return
            it.setPath(path); it.meta = meta
            it.setPos(0, 0); it.setTransform(QTransform.fromTranslate(r.left(), r.top()))
            self._commit(); self.view.viewport().update()
            return
        dlg = TextDialog(self)
        if not dlg.exec():
            return
        meta = dlg.values()
        if not meta["text"].strip():
            return
        path = self._make_text(meta)
        if path is None:
            return
        it = VectorItem(path, "text", meta, name="טקסט: " + meta["text"].split("\n")[0][:20])
        it.setTransform(QTransform.fromTranslate(x, y))
        self._add_items([it])
        self._set_tool("select")

    def _make_text(self, meta):
        path = text_to_path(meta["text"], meta["family"], meta["bold"], meta["italic"], meta["height"],
                            meta["spacing"], meta["line_spacing"], meta["align"], meta["weld"])
        if path.isEmpty():
            QMessageBox.warning(self, APP_NAME, "לא ניתן ליצור קווי מתאר לטקסט בגופן הזה.")
            return None
        return path

    # ================================================================ cutting
    def send_to_cut(self):
        items = [i for i in self.items() if i.isVisible()]
        if not items:
            QMessageBox.information(self, APP_NAME, "אין אובייקטים לחיתוך."); return
        dlg = CutDialog(self, items, self.scene.page_h, self.scene.page_w)
        if self.selected():
            dlg.only_sel.setChecked(True)
        dlg.exec()
        self._update_status()

    def comm_settings(self):
        CommDialog(self).exec()
        self._update_status()

    def about(self):
        QMessageBox.about(self, "אודות", f"<b>{APP_NAME}</b><br>גרסה 1.0<br><br>"
                          "תוכנת עיצוב וחיתוך ויניל לפלוטר Roland CAMM-1 PNC-1100.<br>"
                          "תקשורת RS-232 / Parallel, פקודות CAMM-GL I.")

    def closeEvent(self, e):
        if self._maybe_save():
            try:
                self.scene.selectionChanged.disconnect(self._sel_changed)
            except (RuntimeError, TypeError):
                pass
            e.accept()
        else:
            e.ignore()
