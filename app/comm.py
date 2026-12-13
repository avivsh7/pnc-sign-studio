"""Plotter communication: RS-232 (pyserial), Parallel (Windows raw printer / LPT port), or file."""
import sys
import time
from PySide6.QtCore import QObject, Signal, QThread, QSettings

DEFAULTS = {
    "type": "serial", "port": "COM1", "baud": 9600, "bytesize": 8, "parity": "N",
    "stopbits": 1, "flow": "rtscts", "printer": "", "lpt_path": "LPT1", "parallel_mode": "printer",
    "chunk": 256, "timeout": 30,
}


def load_comm_settings():
    st = QSettings("PNC1100", "SignStudio")
    d = {}
    for k, v in DEFAULTS.items():
        val = st.value("comm/" + k, v)
        if isinstance(v, int) and not isinstance(v, bool):
            try:
                val = int(float(val))
            except (TypeError, ValueError):
                val = v
        d[k] = val
    return d


def save_comm_settings(d):
    st = QSettings("PNC1100", "SignStudio")
    for k, v in d.items():
        st.setValue("comm/" + k, v)


def list_serial_ports():
    try:
        from serial.tools import list_ports
        return [(p.device, p.description) for p in list_ports.comports()]
    except Exception:
        return []


def list_printers():
    if sys.platform != "win32":
        return []
    try:
        import win32print
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        return [p[2] for p in win32print.EnumPrinters(flags)]
    except Exception:
        return []


def describe(d):
    if d["type"] == "serial":
        return f"RS-232 {d['port']} {d['baud']}"
    if d["type"] == "parallel":
        return f"Parallel {d['printer'] if d['parallel_mode'] == 'printer' else d['lpt_path']}"
    return "קובץ"


def _open_serial(d):
    import serial
    return serial.Serial(
        port=d["port"], baudrate=int(d["baud"]), bytesize=int(d["bytesize"]),
        parity={"N": serial.PARITY_NONE, "E": serial.PARITY_EVEN, "O": serial.PARITY_ODD}[d["parity"]],
        stopbits={1: serial.STOPBITS_ONE, 2: serial.STOPBITS_TWO}[int(d["stopbits"])],
        rtscts=d["flow"] == "rtscts", xonxoff=d["flow"] == "xonxoff",
        timeout=2, write_timeout=int(d["timeout"]))


def send_bytes(d, data: bytes, progress=None, cancelled=lambda: False, log=print):
    """Blocking send. Raises on error."""
    if d["type"] == "serial":
        ser = _open_serial(d)
        log(f"פתיחת {d['port']} ({d['baud']},{d['bytesize']}{d['parity']}{d['stopbits']}, בקרת זרימה: {d['flow']})")
        try:
            chunk = max(16, int(d["chunk"]))
            for i in range(0, len(data), chunk):
                if cancelled():
                    log("השליחה בוטלה"); return False
                ser.write(data[i:i + chunk])
                ser.flush()
                if progress:
                    progress(min(len(data), i + chunk), len(data))
            log(f"נשלחו {len(data)} בתים")
            return True
        finally:
            ser.close()
    elif d["type"] == "parallel":
        if d["parallel_mode"] == "printer":
            if sys.platform != "win32":
                raise RuntimeError("שליחה למדפסת Windows זמינה רק ב-Windows")
            import win32print
            h = win32print.OpenPrinter(d["printer"])
            try:
                win32print.StartDocPrinter(h, 1, ("PNC-1100 Sign Studio", None, "RAW"))
                win32print.StartPagePrinter(h)
                chunk = 4096
                for i in range(0, len(data), chunk):
                    if cancelled():
                        log("השליחה בוטלה"); break
                    win32print.WritePrinter(h, data[i:i + chunk])
                    if progress:
                        progress(min(len(data), i + chunk), len(data))
                win32print.EndPagePrinter(h)
                win32print.EndDocPrinter(h)
            finally:
                win32print.ClosePrinter(h)
            log(f"נשלחו {len(data)} בתים למדפסת {d['printer']}")
            return True
        else:
            with open(d["lpt_path"], "wb", buffering=0) as f:
                chunk = 512
                for i in range(0, len(data), chunk):
                    if cancelled():
                        log("השליחה בוטלה"); return False
                    f.write(data[i:i + chunk])
                    if progress:
                        progress(min(len(data), i + chunk), len(data))
            log(f"נשלחו {len(data)} בתים ל-{d['lpt_path']}")
            return True
    raise RuntimeError("סוג חיבור לא נתמך")


def test_connection(d, log=print):
    """Open the port, send a harmless init, try to read a reply (serial only)."""
    if d["type"] == "serial":
        ser = _open_serial(d)
        try:
            log(f"הפורט {d['port']} נפתח בהצלחה")
            try:
                log(f"CTS={ser.cts} DSR={ser.dsr}")
            except Exception:
                pass
            ser.write(b";IN;OA;")
            ser.flush()
            time.sleep(0.8)
            reply = ser.read(ser.in_waiting or 0)
            if reply:
                log("תשובה מהפלוטר: " + reply.decode("latin-1", "replace").strip())
            else:
                log("נשלחה פקודת אתחול. לא התקבלה תשובה (תקין בפלוטרים רבים).")
            return True
        finally:
            ser.close()
    elif d["type"] == "parallel":
        send_bytes(d, b";IN;", log=log)
        return True
    log("מצב קובץ: אין מה לבדוק")
    return True


class SendWorker(QThread):
    progress = Signal(int, int)
    message = Signal(str)
    done = Signal(bool, str)

    def __init__(self, settings, data: bytes):
        super().__init__()
        self.settings = settings
        self.data = data
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            ok = send_bytes(self.settings, self.data, progress=lambda a, b: self.progress.emit(a, b),
                            cancelled=lambda: self._cancel, log=lambda m: self.message.emit(m))
            self.done.emit(bool(ok), "")
        except Exception as e:  # noqa
            self.done.emit(False, str(e))
