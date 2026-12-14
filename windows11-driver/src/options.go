package main

// Option 1: virtual printer (built-in XPS driver -> file) + background converter.
// Option 2: dedicated PNC-1100 printer driver (user-mode GDI driver DLL).

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"unsafe"

	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

const (
	opt1Printer = "PNC-1100 Option 1 - Cut"
	opt2Printer = "PNC-1100 Option 2 - Driver"
	opt2Driver  = "Roland PNC-1100 CAMM-GL"
	xpsDriver   = "Microsoft XPS Document Writer v4"
	watcherName = "PNC1100Watch.exe"
	runKey      = `SOFTWARE\Microsoft\Windows\CurrentVersion\Run`
	runValue    = "RolandPNC1100Watch"
)

func spoolDir() string    { return filepath.Join(dataDir(), "spool") }
func spoolFile() string   { return filepath.Join(spoolDir(), "job.xps") }
func watcherPath() string { return filepath.Join(appDir(), watcherName) }

func hidden(name string, args ...string) error {
	cmd := exec.Command(name, args...)
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	return cmd.Run()
}

func stopWatcher() { hidden("taskkill.exe", "/F", "/IM", watcherName) }

func startWatcher() {
	cmd := exec.Command(watcherPath())
	cmd.Start()
}

// ---------- Option 1 ----------

func installOption1() error {
	if err := os.MkdirAll(spoolDir(), 0777); err != nil {
		return err
	}
	// spooler writes the job file, the converter (running as the user) reads and deletes it
	hidden("icacls.exe", spoolDir(), "/grant", "*S-1-5-32-545:(OI)(CI)M", "/grant", "*S-1-5-18:(OI)(CI)F", "/T", "/Q")
	stopWatcher()
	if err := os.WriteFile(watcherPath(), watcherExe, 0755); err != nil {
		return fmt.Errorf("cannot write converter: %v", err)
	}
	script := fmt.Sprintf(`
$ErrorActionPreference = 'Stop'
$drv = %s; $name = %s; $port = %s
if (-not (Get-PrinterDriver -Name $drv -ErrorAction SilentlyContinue)) {
  try { Add-PrinterDriver -Name $drv }
  catch {
    try { Enable-WindowsOptionalFeature -Online -FeatureName 'Printing-XPSServices-Features' -All -NoRestart | Out-Null } catch {}
    Add-PrinterDriver -Name $drv
  }
}
if (Get-Printer -Name $name -ErrorAction SilentlyContinue) { Remove-Printer -Name $name }
if (-not (Get-PrinterPort -Name $port -ErrorAction SilentlyContinue)) { Add-PrinterPort -Name $port }
Add-Printer -Name $name -DriverName $drv -PortName $port
'OK'`, psq(xpsDriver), psq(opt1Printer), psq(spoolFile()))
	out, err := powershell(script)
	if err != nil || !strings.HasSuffix(out, "OK") {
		return fmt.Errorf("%s", out)
	}
	if k, _, err := registry.CreateKey(registry.LOCAL_MACHINE, runKey, registry.SET_VALUE); err == nil {
		k.SetStringValue(runValue, `"`+watcherPath()+`"`)
		k.Close()
	}
	startWatcher()
	return nil
}

func removeOption1() {
	stopWatcher()
	powershell(fmt.Sprintf(`
if (Get-Printer -Name %[1]s -ErrorAction SilentlyContinue) { Remove-Printer -Name %[1]s }
Start-Sleep -Milliseconds 500
if (Get-PrinterPort -Name %[2]s -ErrorAction SilentlyContinue) { Remove-PrinterPort -Name %[2]s }`, psq(opt1Printer), psq(spoolFile())))
	if k, err := registry.OpenKey(registry.LOCAL_MACHINE, runKey, registry.SET_VALUE); err == nil {
		k.DeleteValue(runValue)
		k.Close()
	}
}

// ---------- Option 2 ----------

type driverInfo3 struct {
	Version         uint32
	Name            *uint16
	Environment     *uint16
	DriverPath      *uint16
	DataFile        *uint16
	ConfigFile      *uint16
	HelpFile        *uint16
	DependentFiles  *uint16
	MonitorName     *uint16
	DefaultDataType *uint16
}

var pAddPrinterDriverEx = winspool.NewProc("AddPrinterDriverExW")

func addDriver(srcDir string) error {
	u := func(s string) *uint16 { p, _ := windows.UTF16PtrFromString(s); return p }
	di := driverInfo3{
		Version:     3,
		Name:        u(opt2Driver),
		Environment: u("Windows x64"),
		DriverPath:  u(filepath.Join(srcDir, "PNC1100.DLL")),
		DataFile:    u(filepath.Join(srcDir, "PNC1100.INI")),
		ConfigFile:  u(filepath.Join(srcDir, "PNC1100UI.DLL")),
	}
	const APD_COPY_ALL_FILES, APD_COPY_FROM_DIRECTORY = 0x4, 0x10
	r, _, e := pAddPrinterDriverEx.Call(0, 3, uintptr(unsafe.Pointer(&di)), APD_COPY_ALL_FILES|APD_COPY_FROM_DIRECTORY)
	if r == 0 {
		return fmt.Errorf("Windows refused the driver (%v). If 'Windows protected print mode' is on, turn it off and try again", e)
	}
	return nil
}

func installOption2(c config) error {
	if c.Port == "" {
		return errors.New("no plotter connection configured")
	}
	port := c.Port
	if c.Mode == "com" {
		port = strings.TrimSuffix(c.Port, ":") + ":"
		// serial settings used by the Windows port: baud, no parity, 8 bits, 1 stop, hardware handshake
		if k, _, err := registry.CreateKey(registry.LOCAL_MACHINE, `SOFTWARE\Microsoft\Windows NT\CurrentVersion\Ports`, registry.SET_VALUE); err == nil {
			k.SetStringValue(port, fmt.Sprintf("%d,n,8,1,p", c.Baud))
			k.Close()
		}
	}
	src, err := os.MkdirTemp("", "pnc1100drv")
	if err != nil {
		return err
	}
	defer os.RemoveAll(src)
	for _, n := range []string{"PNC1100.DLL", "PNC1100UI.DLL"} {
		if err := os.WriteFile(filepath.Join(src, n), driverDLL, 0644); err != nil {
			return err
		}
	}
	os.WriteFile(filepath.Join(src, "PNC1100.INI"), []byte("[PNC1100]\r\nModel=Roland CAMM-1 PNC-1100\r\nLanguage=CAMM-GL\r\n"), 0644)

	powershell(fmt.Sprintf(`
if (Get-Printer -Name %[1]s -ErrorAction SilentlyContinue) { Remove-Printer -Name %[1]s }
if (Get-PrinterDriver -Name %[2]s -ErrorAction SilentlyContinue) { Remove-PrinterDriver -Name %[2]s }`, psq(opt2Printer), psq(opt2Driver)))
	if err := addDriver(src); err != nil {
		return err
	}
	out, err := powershell(fmt.Sprintf(`
$ErrorActionPreference = 'Stop'
if (-not (Get-PrinterPort -Name %[3]s -ErrorAction SilentlyContinue)) { Add-PrinterPort -Name %[3]s }
Add-Printer -Name %[1]s -DriverName %[2]s -PortName %[3]s
'OK'`, psq(opt2Printer), psq(opt2Driver), psq(port)))
	if err != nil || !strings.HasSuffix(out, "OK") {
		return fmt.Errorf("%s", out)
	}
	return nil
}

func removeOption2() {
	powershell(fmt.Sprintf(`
if (Get-Printer -Name %[1]s -ErrorAction SilentlyContinue) { Remove-Printer -Name %[1]s }
Start-Sleep -Milliseconds 500
if (Get-PrinterDriver -Name %[2]s -ErrorAction SilentlyContinue) { Remove-PrinterDriver -Name %[2]s }`, psq(opt2Printer), psq(opt2Driver)))
}

// installs both options and reports each one separately
func installOptions(c config) {
	say("\nOption 1 (virtual printer + converter): installing...")
	if err := installOption1(); err != nil {
		say("   FAILED: %v", err)
	} else {
		say("   OK - printer \"%s\"", opt1Printer)
	}
	say("Option 2 (dedicated PNC-1100 driver): installing...")
	if err := installOption2(c); err != nil {
		say("   FAILED: %v", err)
	} else {
		say("   OK - printer \"%s\"", opt2Printer)
	}
}

func printersPresent() string {
	out, _ := powershell(fmt.Sprintf(`Get-Printer | Where-Object { $_.Name -in @(%s,%s,%s) } | ForEach-Object { $_.Name + '  [' + $_.PortName + ']' }`,
		psq(printerName), psq(opt1Printer), psq(opt2Printer)))
	return out
}
