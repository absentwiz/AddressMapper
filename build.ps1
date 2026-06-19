# Build AddressMapper into a single Windows executable: dist\AddressMapper.exe
# Run from the project root:  powershell -ExecutionPolicy Bypass -File .\build.ps1
# PyInstaller cannot cross-compile, so run this on Windows.

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root

$venv = Join-Path $root ".venv"
$py = Join-Path $venv "Scripts\python.exe"

if (-not (Test-Path $py)) {
    Write-Host "Creating virtual environment..."
    python -m venv $venv
}

Write-Host "Installing dependencies..."
& $py -m pip install --upgrade pip
& $py -m pip install -r (Join-Path $root "requirements.txt")
& $py -m pip install pyinstaller

Write-Host "Building executable..."
& $py -m PyInstaller `
    --noconfirm --clean `
    --onefile --windowed `
    --name AddressMapper `
    --collect-all tkintermapview `
    --hidden-import PIL._tkinter_finder `
    (Join-Path $root "main.py")

Write-Host ""
Write-Host "Done. Executable: $(Join-Path $root 'dist\AddressMapper.exe')"
