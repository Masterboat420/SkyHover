param([switch]$DebugConsole)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$venv = Join-Path $root ".venv\Scripts"
if ($DebugConsole) {
    & (Join-Path $venv "python.exe") -m skyhover.app
} else {
    Start-Process -FilePath (Join-Path $venv "pythonw.exe") -ArgumentList @("-m", "skyhover.app") -WorkingDirectory $root
}
