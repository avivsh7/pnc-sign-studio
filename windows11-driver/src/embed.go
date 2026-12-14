//go:build !watcher

package main

import _ "embed"

//go:embed driver/PNC1100.DLL
var driverDLL []byte

//go:embed build/PNC1100Watch.exe
var watcherExe []byte

const isWatcherBuild = false
