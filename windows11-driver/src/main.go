// Roland PNC-1100 for Windows 11 x64
// One EXE: installer + plotter utility.
//
// How it works (no kernel driver, no driver signing needed):
//   - The CH340 USB-to-Centronics adapter (USB\VID_1A86&PID_7584) is a standard
//     USB Printer Class device. Windows 11 loads its own usbprint driver and
//     creates a USB00x printer port for it.
//   - We create a Windows printer "Roland PNC-1100" on that port, using the
//     built-in "Generic / Text Only" driver with RAW datatype, so CAMM-GL / HP-GL
//     data from cutting software reaches the plotter byte-for-byte.
//   - The utility can also talk to the plotter directly over a COM (RS-232) port.
package main

import (
	"bufio"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

const (
	appName     = "Roland PNC-1100"
	appVersion  = "2.0.0"
	printerName = "Roland PNC-1100"
	exeName     = "PNC1100.exe"
	uninstKey   = `SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\RolandPNC1100`
	usbPrintIfc = `SYSTEM\CurrentControlSet\Control\DeviceClasses\{28d78fad-5a12-11d1-ae5b-0000f803a8c2}`
	ch340ID     = "VID_1A86&PID_7584"
	genericDrv  = "Generic / Text Only"
)

var in = bufio.NewReader(os.Stdin)

// ---------- paths & config ----------

func appDir() string  { return filepath.Join(os.Getenv("ProgramFiles"), appName) }
func dataDir() string { return filepath.Join(os.Getenv("ProgramData"), appName) }
func cfgPath() string { return filepath.Join(dataDir(), "config.ini") }
func installedExe() string {
	return filepath.Join(appDir(), exeName)
}

type config struct {
	Mode    string // "usb" or "com"
	Printer string
	Port    string // USB001 or COM3
	Baud    int
}

func loadConfig() config {
	c := config{Mode: "usb", Printer: printerName, Baud: 9600}
	b, err := os.ReadFile(cfgPath())
	if err != nil {
		return c
	}
	for _, line := range strings.Split(string(b), "\n") {
		k, v, ok := strings.Cut(strings.TrimSpace(line), "=")
		if !ok {
			continue
		}
		switch k {
		case "mode":
			c.Mode = v
		case "printer":
			c.Printer = v
		case "port":
			c.Port = v
		case "baud":
			if n, err := strconv.Atoi(v); err == nil {
				c.Baud = n
			}
		}
	}
	return c
}

func saveConfig(c config) error {
	if err := os.MkdirAll(dataDir(), 0755); err != nil {
		return err
	}
	s := fmt.Sprintf("mode=%s\r\nprinter=%s\r\nport=%s\r\nbaud=%d\r\n", c.Mode, c.Printer, c.Port, c.Baud)
	return os.WriteFile(cfgPath(), []byte(s), 0644)
}

// ---------- console helpers ----------

func say(f string, a ...any) { fmt.Printf(f+"\n", a...) }

func ask(prompt string) string {
	fmt.Print(prompt)
	s, _ := in.ReadString('\n')
	return strings.TrimSpace(s)
}

func pause() { ask("\nPress Enter to continue...") }

func powershell(script string) (string, error) {
	cmd := exec.Command("powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script)
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	out, err := cmd.CombinedOutput()
	return strings.TrimSpace(string(out)), err
}

func psq(s string) string { return "'" + strings.ReplaceAll(s, "'", "''") + "'" }

// ---------- elevation ----------

func isAdmin() bool { return windows.GetCurrentProcessToken().IsElevated() }

var pShellExecuteEx = windows.NewLazySystemDLL("shell32.dll").NewProc("ShellExecuteExW")

type shellExecuteInfo struct {
	Size        uint32
	Mask        uint32
	Hwnd        uintptr
	Verb        *uint16
	File        *uint16
	Parameters  *uint16
	Directory   *uint16
	Show        int32
	InstApp     uintptr
	IDList      uintptr
	Class       *uint16
	KeyClass    uintptr
	HotKey      uint32
	IconMonitor uintptr
	Process     windows.Handle
}

// relaunch self as administrator with the given args and wait for it
func runElevated(args string) error {
	exe, _ := os.Executable()
	verb, _ := windows.UTF16PtrFromString("runas")
	file, _ := windows.UTF16PtrFromString(exe)
	params, _ := windows.UTF16PtrFromString(args)
	info := &shellExecuteInfo{
		Mask:       0x00000040, // SEE_MASK_NOCLOSEPROCESS
		Verb:       verb,
		File:       file,
		Parameters: params,
		Show:       windows.SW_SHOWNORMAL,
	}
	info.Size = uint32(unsafe.Sizeof(*info))
	if r, _, e := pShellExecuteEx.Call(uintptr(unsafe.Pointer(info))); r == 0 {
		return e
	}
	if info.Process != 0 {
		windows.WaitForSingleObject(info.Process, windows.INFINITE)
		windows.CloseHandle(info.Process)
	}
	return nil
}

// ---------- hardware detection ----------

// USB printer ports created by Windows for the CH340 parallel adapter.
func findCH340Ports() []string {
	k, err := registry.OpenKey(registry.LOCAL_MACHINE, usbPrintIfc, registry.ENUMERATE_SUB_KEYS)
	if err != nil {
		return nil
	}
	defer k.Close()
	subs, _ := k.ReadSubKeyNames(-1)
	seen := map[string]bool{}
	var ports []string
	for _, s := range subs {
		if !strings.Contains(strings.ToUpper(s), ch340ID) {
			continue
		}
		dp, err := registry.OpenKey(k, s+`\#\Device Parameters`, registry.QUERY_VALUE)
		if err != nil {
			continue
		}
		base, _, e1 := dp.GetStringValue("Base Name")
		num, _, e2 := dp.GetIntegerValue("Port Number")
		dp.Close()
		if e1 != nil || e2 != nil {
			continue
		}
		p := fmt.Sprintf("%s%03d", base, num)
		if !seen[p] {
			seen[p] = true
			ports = append(ports, p)
		}
	}
	return ports
}

// All USB printer ports known to the spooler (fallback if CH340 not identified).
func spoolerUSBPorts() []string {
	out, err := powershell(`Get-PrinterPort | Where-Object Name -like 'USB*' | ForEach-Object { $_.Name + '|' + $_.Description }`)
	if err != nil || out == "" {
		return nil
	}
	return strings.Split(strings.ReplaceAll(out, "\r", ""), "\n")
}

func comPorts() []string {
	k, err := registry.OpenKey(registry.LOCAL_MACHINE, `HARDWARE\DEVICEMAP\SERIALCOMM`, registry.QUERY_VALUE)
	if err != nil {
		return nil
	}
	defer k.Close()
	names, _ := k.ReadValueNames(-1)
	var ports []string
	for _, n := range names {
		if v, _, err := k.GetStringValue(n); err == nil {
			ports = append(ports, v)
		}
	}
	sort.Strings(ports)
	return ports
}

// ---------- Windows printer queue ----------

func createPrinter(port string) error {
	script := fmt.Sprintf(`
$ErrorActionPreference = 'Stop'
$drv = %s; $name = %s; $port = %s
if (-not (Get-PrinterDriver -Name $drv -ErrorAction SilentlyContinue)) {
  try { Add-PrinterDriver -Name $drv }
  catch {
    $infs = Get-ChildItem "$env:WINDIR\System32\DriverStore\FileRepository" -Recurse -Include 'prnge*.inf','ntprint.inf' -ErrorAction SilentlyContinue
    $ok = $false
    foreach ($i in $infs) { try { Add-PrinterDriver -Name $drv -InfPath $i.FullName; $ok = $true; break } catch {} }
    if (-not $ok) { throw "Could not install the built-in '$drv' driver." }
  }
}
if (-not (Get-PrinterPort -Name $port -ErrorAction SilentlyContinue)) { throw "Port $port not found. Is the plotter adapter plugged in?" }
if (Get-Printer -Name $name -ErrorAction SilentlyContinue) { Remove-Printer -Name $name }
Add-Printer -Name $name -DriverName $drv -PortName $port
Set-Printer -Name $name -Datatype 'RAW' -PrintProcessor 'winprint'
'OK'`, psq(genericDrv), psq(printerName), psq(port))
	out, err := powershell(script)
	if err != nil || !strings.HasSuffix(out, "OK") {
		return fmt.Errorf("%s", out)
	}
	return nil
}

func removePrinter() {
	powershell(fmt.Sprintf(`if (Get-Printer -Name %[1]s -ErrorAction SilentlyContinue) { Remove-Printer -Name %[1]s }`, psq(printerName)))
}

// ---------- sending data ----------

var (
	winspool          = windows.NewLazySystemDLL("winspool.drv")
	pOpenPrinter      = winspool.NewProc("OpenPrinterW")
	pClosePrinter     = winspool.NewProc("ClosePrinter")
	pStartDocPrinter  = winspool.NewProc("StartDocPrinterW")
	pEndDocPrinter    = winspool.NewProc("EndDocPrinter")
	pStartPagePrinter = winspool.NewProc("StartPagePrinter")
	pEndPagePrinter   = winspool.NewProc("EndPagePrinter")
	pWritePrinter     = winspool.NewProc("WritePrinter")
)

type docInfo1 struct {
	DocName    *uint16
	OutputFile *uint16
	Datatype   *uint16
}

func sendRawPrinter(printer, jobName string, data []byte) error {
	var h windows.Handle
	name, _ := windows.UTF16PtrFromString(printer)
	if r, _, e := pOpenPrinter.Call(uintptr(unsafe.Pointer(name)), uintptr(unsafe.Pointer(&h)), 0); r == 0 {
		return fmt.Errorf("cannot open printer %q: %v", printer, e)
	}
	defer pClosePrinter.Call(uintptr(h))
	doc, _ := windows.UTF16PtrFromString(jobName)
	raw, _ := windows.UTF16PtrFromString("RAW")
	di := docInfo1{DocName: doc, Datatype: raw}
	if r, _, e := pStartDocPrinter.Call(uintptr(h), 1, uintptr(unsafe.Pointer(&di))); r == 0 {
		return fmt.Errorf("StartDocPrinter: %v", e)
	}
	defer pEndDocPrinter.Call(uintptr(h))
	pStartPagePrinter.Call(uintptr(h))
	defer pEndPagePrinter.Call(uintptr(h))
	var written uint32
	if r, _, e := pWritePrinter.Call(uintptr(h), uintptr(unsafe.Pointer(&data[0])), uintptr(len(data)), uintptr(unsafe.Pointer(&written))); r == 0 {
		return fmt.Errorf("WritePrinter: %v", e)
	}
	if int(written) != len(data) {
		return fmt.Errorf("only %d of %d bytes written", written, len(data))
	}
	return nil
}

func sendSerial(port string, baud int, data []byte) error {
	path, _ := windows.UTF16PtrFromString(`\\.\` + port)
	h, err := windows.CreateFile(path, windows.GENERIC_READ|windows.GENERIC_WRITE, 0, nil, windows.OPEN_EXISTING, 0, 0)
	if err != nil {
		return fmt.Errorf("cannot open %s: %v", port, err)
	}
	defer windows.CloseHandle(h)
	var dcb windows.DCB
	dcb.DCBlength = uint32(unsafe.Sizeof(dcb))
	if err := windows.GetCommState(h, &dcb); err != nil {
		return err
	}
	dcb.BaudRate = uint32(baud)
	dcb.ByteSize = 8
	dcb.Parity = windows.NOPARITY
	dcb.StopBits = windows.ONESTOPBIT
	// fBinary | fOutxCtsFlow | DTR enable | RTS handshake (hardware flow control)
	dcb.Flags = 0x1 | 0x4 | windows.DTR_CONTROL_ENABLE | windows.RTS_CONTROL_HANDSHAKE
	if err := windows.SetCommState(h, &dcb); err != nil {
		return err
	}
	to := windows.CommTimeouts{WriteTotalTimeoutConstant: 120000}
	windows.SetCommTimeouts(h, &to)
	for off := 0; off < len(data); {
		end := off + 512
		if end > len(data) {
			end = len(data)
		}
		var n uint32
		if err := windows.WriteFile(h, data[off:end], &n, nil); err != nil {
			return err
		}
		if n == 0 {
			return errors.New("plotter is not accepting data (timeout) - check cable, power and that it is ON-LINE")
		}
		off += int(n)
	}
	return nil
}

func send(c config, job string, data []byte) error {
	if len(data) == 0 {
		return errors.New("nothing to send")
	}
	if c.Mode == "com" {
		return sendSerial(c.Port, c.Baud, data)
	}
	return sendRawPrinter(c.Printer, job, data)
}

// ---------- CAMM-GL test jobs (units: 0.025 mm, 40 units = 1 mm) ----------

const testComm = "IN;PA;PU0,0;"
const testCut = "IN;PA;PU200,200;PD1000,200,1000,1000,200,1000,200,200;PU0,0;" // 20 mm square, 5 mm from origin

// ---------- install / uninstall ----------

func createShortcut(lnk, target, args, desc string) {
	powershell(fmt.Sprintf(`$s=(New-Object -ComObject WScript.Shell).CreateShortcut(%s); $s.TargetPath=%s; $s.Arguments=%s; $s.Description=%s; $s.Save()`,
		psq(lnk), psq(target), psq(args), psq(desc)))
}

func shortcutPaths() (startMenu, desktop, sendTo string) {
	startMenu = filepath.Join(os.Getenv("ProgramData"), `Microsoft\Windows\Start Menu\Programs`, appName+".lnk")
	desktop = filepath.Join(os.Getenv("PUBLIC"), "Desktop", appName+".lnk")
	sendTo = filepath.Join(os.Getenv("APPDATA"), `Microsoft\Windows\SendTo`, appName+".lnk")
	return
}

func install() error {
	say("\n=== Installing %s for Windows 11 x64 ===\n", appName)
	self, _ := os.Executable()
	if err := os.MkdirAll(appDir(), 0755); err != nil {
		return err
	}
	if !strings.EqualFold(filepath.Clean(self), filepath.Clean(installedExe())) {
		b, err := os.ReadFile(self)
		if err != nil {
			return err
		}
		if err := os.WriteFile(installedExe(), b, 0755); err != nil {
			return err
		}
	}
	say("[1/3] Program files copied to %s", appDir())

	say("[2/3] Setting up the plotter connection and printers...")
	configure()

	exe := installedExe()
	sm, dt, st := shortcutPaths()
	createShortcut(sm, exe, "", appName+" utility")
	createShortcut(dt, exe, "", appName+" utility")
	createShortcut(st, exe, "--send", "Send a PLT/HPGL file to the "+appName)
	k, _, err := registry.CreateKey(registry.LOCAL_MACHINE, uninstKey, registry.SET_VALUE)
	if err == nil {
		k.SetStringValue("DisplayName", appName+" Driver for Windows 11")
		k.SetStringValue("DisplayVersion", appVersion)
		k.SetStringValue("Publisher", "Aviv Shoshan")
		k.SetStringValue("InstallLocation", appDir())
		k.SetStringValue("DisplayIcon", exe)
		k.SetStringValue("UninstallString", `"`+exe+`" --uninstall`)
		k.SetDWordValue("NoModify", 1)
		k.SetDWordValue("NoRepair", 1)
		k.Close()
	}
	say("[3/3] Shortcuts created (Start menu, Desktop, right-click > Send to).")
	say("\nInstallation complete.")
	return nil
}

func setupConnection() error {
	c := loadConfig()
	type opt struct{ label, mode, port string }
	var opts []opt
	ch := findCH340Ports()
	for _, p := range ch {
		opts = append(opts, opt{fmt.Sprintf("USB-Centronics adapter (CH340) on %s  [recommended]", p), "usb", p})
	}
	if len(ch) == 0 {
		for _, l := range spoolerUSBPorts() {
			name, desc, _ := strings.Cut(l, "|")
			opts = append(opts, opt{fmt.Sprintf("USB printer port %s (%s)", name, desc), "usb", name})
		}
	}
	for _, p := range comPorts() {
		opts = append(opts, opt{fmt.Sprintf("Serial RS-232 on %s", p), "com", p})
	}
	if len(opts) == 0 {
		return errors.New("no USB adapter or COM port found - connect the adapter, turn the plotter on, wait 10 seconds and try again")
	}
	say("\nAvailable connections:")
	for i, o := range opts {
		say("  %d) %s", i+1, o.label)
	}
	choice := 1
	if len(opts) > 1 {
		if s := ask(fmt.Sprintf("Choose [1-%d] (Enter = 1): ", len(opts))); s != "" {
			n, err := strconv.Atoi(s)
			if err != nil || n < 1 || n > len(opts) {
				return errors.New("invalid choice")
			}
			choice = n
		}
	}
	o := opts[choice-1]
	c.Mode, c.Port = o.mode, o.port
	if o.mode == "usb" {
		say("Creating Windows printer \"%s\" on %s ...", printerName, o.port)
		if err := createPrinter(o.port); err != nil {
			return err
		}
		c.Printer = printerName
		say("Printer created. Cutting programs can now select \"%s\".", printerName)
	} else {
		if s := ask(fmt.Sprintf("Baud rate (Enter = %d, must match plotter DIP switches): ", c.Baud)); s != "" {
			if n, err := strconv.Atoi(s); err == nil {
				c.Baud = n
			}
		}
		say("Serial mode: %s, %d baud, 8 data bits, no parity, 1 stop bit, hardware handshake.", c.Port, c.Baud)
		say("In your cutting program choose the same COM port and settings.")
	}
	return saveConfig(c)
}

// connection + all printers (raw, option 1, option 2)
func configure() {
	if err := setupConnection(); err != nil {
		say("Connection setup did not finish: %v", err)
		say("You can run it again later from the menu (option 4).")
	}
	installOptions(loadConfig())
}

func uninstall() {
	say("Removing %s ...", appName)
	removePrinter()
	removeOption1()
	removeOption2()
	sm, dt, st := shortcutPaths()
	os.Remove(sm)
	os.Remove(dt)
	os.Remove(st)
	registry.DeleteKey(registry.LOCAL_MACHINE, uninstKey)
	os.RemoveAll(dataDir())
	// the running EXE can't delete itself; remove the folder a few seconds after exit
	cmd := exec.Command("cmd.exe", "/C", fmt.Sprintf(`ping -n 4 127.0.0.1 >nul & rmdir /S /Q "%s"`, appDir()))
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	cmd.Start()
	say("Uninstalled.")
}

// ---------- user actions ----------

func sendFile(path string) {
	path = strings.Trim(strings.TrimSpace(path), `"`)
	data, err := os.ReadFile(path)
	if err != nil {
		say("Cannot read file: %v", err)
		return
	}
	c := loadConfig()
	say("Sending %s (%d bytes) to the plotter...", filepath.Base(path), len(data))
	if err := send(c, filepath.Base(path), data); err != nil {
		say("ERROR: %v", err)
		return
	}
	say("Sent.")
}

func status() {
	c := loadConfig()
	say("\nVersion:    %s", appVersion)
	if c.Port == "" {
		say("Connection: not configured yet (use option 4)")
	} else if c.Mode == "usb" {
		say("Connection: USB-Centronics adapter, Windows printer \"%s\" on %s", c.Printer, c.Port)
	} else {
		say("Connection: Serial %s @ %d baud, 8N1, hardware handshake", c.Port, c.Baud)
	}
	if p := findCH340Ports(); len(p) > 0 {
		say("CH340 adapter ports seen by Windows: %s", strings.Join(p, ", "))
	} else {
		say("CH340 adapter: not seen by Windows")
	}
	if cp := comPorts(); len(cp) > 0 {
		say("COM ports present: %s", strings.Join(cp, ", "))
	}
	say("\nInstalled printers:\n%s", printersPresent())
}

func elevatedOrRelaunch(flag string) {
	if isAdmin() {
		switch flag {
		case "--setup":
			configure()
		case "--uninstall":
			uninstall()
		}
		return
	}
	if err := runElevated(flag); err != nil {
		say("Administrator permission is required: %v", err)
	}
}

func menu() {
	for {
		say("\n==============================================")
		say("   %s  -  Windows 11 utility  v%s", appName, appVersion)
		say("==============================================")
		say("  1) Test communication (plotter initializes, no cutting)")
		say("  2) Test cut (20 mm square)")
		say("  3) Send a cutting file (.plt / .hpgl) to the plotter")
		say("  4) Change connection / reinstall printers (options 1 and 2)")
		say("  5) Status")
		say("  6) Uninstall")
		say("  0) Exit")
		switch ask("\nChoice: ") {
		case "1":
			if err := send(loadConfig(), "PNC-1100 communication test", []byte(testComm)); err != nil {
				say("ERROR: %v", err)
			} else {
				say("Sent. The plotter should react (head moves to origin).")
			}
			pause()
		case "2":
			say("Load vinyl and make sure the plotter is ON-LINE.")
			if strings.ToLower(ask("Cut a 20 mm test square now? (y/n): ")) == "y" {
				if err := send(loadConfig(), "PNC-1100 test cut", []byte(testCut)); err != nil {
					say("ERROR: %v", err)
				} else {
					say("Sent.")
				}
			}
			pause()
		case "3":
			say("Tip: you can drag the file into this window.")
			sendFile(ask("File path: "))
			pause()
		case "4":
			elevatedOrRelaunch("--setup")
			pause()
		case "5":
			status()
			pause()
		case "6":
			if strings.ToLower(ask("Uninstall completely? (y/n): ")) == "y" {
				elevatedOrRelaunch("--uninstall")
				return
			}
		case "0", "":
			return
		}
	}
}

func main() {
	if isWatcherBuild {
		runWatcher()
		return
	}
	windows.SetConsoleOutputCP(65001)
	args := os.Args[1:]
	if len(args) > 0 {
		switch args[0] {
		case "--send": // used by right-click > Send to
			for _, f := range args[1:] {
				sendFile(f)
			}
			time.Sleep(3 * time.Second)
			return
		case "--setup", "--uninstall":
			elevatedOrRelaunch(args[0])
			if args[0] == "--setup" {
				pause()
			} else {
				time.Sleep(2 * time.Second)
			}
			return
		case "--install":
			if err := install(); err != nil {
				say("ERROR: %v", err)
			}
			pause()
			return
		}
	}
	self, _ := os.Executable()
	if !strings.EqualFold(filepath.Clean(self), filepath.Clean(installedExe())) {
		// Running the setup EXE: install (needs admin), then open the installed utility.
		if isAdmin() {
			if err := install(); err != nil {
				say("ERROR: %v", err)
				pause()
				return
			}
		} else if err := runElevated("--install"); err != nil {
			say("Administrator permission is required to install: %v", err)
			pause()
			return
		}
		if _, err := os.Stat(installedExe()); err == nil {
			exec.Command(installedExe()).Start()
		}
		return
	}
	menu()
}
