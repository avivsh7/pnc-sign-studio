# Roland PNC-1100 – Windows 11 x64 installer

Download: [release/Roland_PNC1100_Windows11_x64_Setup.exe](release/Roland_PNC1100_Windows11_x64_Setup.exe)

One installer sets up:
- **Roland PNC-1100** – raw printer on the CH340 USB‑Centronics adapter (USB\VID_1A86&PID_7584), for cutting software.
- **PNC-1100 Option 1 - Cut** – virtual printer (built-in XPS driver) + background converter XPS → CAMM-GL.
- **PNC-1100 Option 2 - Driver** – dedicated user-mode GDI printer driver (`src/driver/pnc1100.c`) that outputs CAMM-GL.

Also supports RS-232 (COM) and includes a utility: test cut, send .plt file, change connection, uninstall.

## Build
```
# driver DLL (zig/mingw, needs ddrawint.h etc. from mingw-w64 ddk headers)
zig cc -target x86_64-windows-gnu -O2 -shared -Iinc -o src/driver/PNC1100.DLL src/driver/pnc1100.c src/driver/pnc1100.def -lgdi32 -lwinspool
cd src
GOOS=windows GOARCH=amd64 go build -tags watcher -ldflags "-s -w -H windowsgui" -o build/PNC1100Watch.exe .
GOOS=windows GOARCH=amd64 go build -ldflags "-s -w" -o Roland_PNC1100_Windows11_x64_Setup.exe .
```
Not yet tested on real hardware.
