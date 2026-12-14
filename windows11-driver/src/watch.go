package main

// Background converter for Option 1: waits for print jobs written by the
// virtual printer, converts them to CAMM-GL and sends them to the plotter.

import (
	"fmt"
	"os"
	"path/filepath"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

var pMessageBox = windows.NewLazySystemDLL("user32.dll").NewProc("MessageBoxW")

func msgBox(text string, icon uintptr) {
	const MB_RIGHT, MB_RTLREADING, MB_TOPMOST, MB_SETFOREGROUND = 0x80000, 0x100000, 0x40000, 0x10000
	t, _ := windows.UTF16PtrFromString(text)
	c, _ := windows.UTF16PtrFromString("Roland PNC-1100")
	pMessageBox.Call(0, uintptr(unsafe.Pointer(t)), uintptr(unsafe.Pointer(c)), icon|MB_RIGHT|MB_RTLREADING|MB_TOPMOST|MB_SETFOREGROUND)
}

const (
	iconInfo  = 0x40
	iconError = 0x10
	iconWarn  = 0x30
)

func processJob(path string) {
	defer os.Remove(path)
	b, err := os.ReadFile(path)
	if err != nil {
		go msgBox("שגיאה בקריאת עבודת ההדפסה:\n"+err.Error(), iconError)
		return
	}
	job, err := xpsToCAMMGL(b)
	if err != nil {
		go msgBox("לא הצלחתי להמיר את העבודה לחיתוך:\n"+err.Error(), iconError)
		return
	}
	if job.cuts == 0 {
		msg := "לא נמצאו קווים לחיתוך בעבודה."
		if job.glyphs > 0 {
			msg += "\n\nיש בעבודה טקסט שלא הומר לעקומות.\nב-CorelDRAW: סמן את הטקסט ← Ctrl+Q (Convert to Curves) ← הדפס שוב."
		}
		go msgBox(msg, iconWarn)
		return
	}
	if err := send(loadConfig(), "PNC-1100 cut", job.data); err != nil {
		go msgBox("שליחה לפלוטר נכשלה:\n"+err.Error()+"\n\nבדוק שהפלוטר דולק, מחובר ובמצב ON-LINE.", iconError)
		return
	}
	msg := fmt.Sprintf("העבודה נשלחה לפלוטר: %d צורות לחיתוך.", job.cuts)
	if job.glyphs > 0 {
		msg += "\n\nשים לב: חלק מהטקסט לא הומר לעקומות ולא ייחתך (Ctrl+Q ב-CorelDRAW)."
	}
	go msgBox(msg, iconInfo)
}

func runWatcher() {
	name, _ := windows.UTF16PtrFromString(`Local\RolandPNC1100Watch`)
	h, err := windows.CreateMutex(nil, false, name)
	if err == windows.ERROR_ALREADY_EXISTS {
		return
	}
	defer windows.CloseHandle(h)
	os.MkdirAll(spoolDir(), 0777)
	var lastSize int64 = -1
	for {
		time.Sleep(time.Second)
		fi, err := os.Stat(spoolFile())
		if err != nil {
			lastSize = -1
			continue
		}
		if fi.Size() == 0 || fi.Size() != lastSize {
			lastSize = fi.Size()
			continue
		}
		// size stable: grab the file (fails while the spooler still writes it)
		dst := filepath.Join(spoolDir(), fmt.Sprintf("work-%d.xps", time.Now().UnixNano()))
		if err := os.Rename(spoolFile(), dst); err != nil {
			continue
		}
		lastSize = -1
		processJob(dst)
	}
}
