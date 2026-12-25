$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoDir = Split-Path -Parent $ScriptDir
$BackendDir = Join-Path $RepoDir "backend"
$TauriDir = Join-Path $RepoDir "src-tauri"
$ResourcesBackend = Join-Path $TauriDir "resources\backend"

Write-Host "==> Building slim PyInstaller --onedir Windows backend"
Push-Location $BackendDir
if (Test-Path "dist\filemind-backend") { Remove-Item -Recurse -Force "dist\filemind-backend" }
if (Test-Path "build\filemind-backend") { Remove-Item -Recurse -Force "build\filemind-backend" }

uv run pyinstaller `
  --noconfirm --clean --onedir --noconsole `
  --name filemind-backend `
  --paths . `
  --collect-data jieba `
  --collect-data pypinyin `
  --collect-submodules uvicorn `
  --collect-all watchdog `
  --collect-binaries blake3 `
  --collect-binaries rapidfuzz `
  --hidden-import mammoth `
  --hidden-import pypdf `
  --hidden-import docx `
  --hidden-import openpyxl `
  --hidden-import pptx `
  --hidden-import send2trash `
  --hidden-import send2trash.plat_win_modern `
  --hidden-import send2trash.plat_win_legacy `
  run_sidecar.py
Pop-Location

if (Test-Path $ResourcesBackend) { Remove-Item -Recurse -Force $ResourcesBackend }
New-Item -ItemType Directory -Force -Path $ResourcesBackend | Out-Null
Copy-Item -Recurse -Force (Join-Path $BackendDir "dist\filemind-backend\*") $ResourcesBackend
Write-Host "==> Backend copied to $ResourcesBackend"

Write-Host "==> Building Tauri Windows installers (NSIS + MSI)"
Push-Location $RepoDir
npm run tauri build -- --bundles nsis,msi
Pop-Location

Write-Host "==> Done!"
Write-Host "    NSIS: $TauriDir\target\release\bundle\nsis\"
Write-Host "    MSI:  $TauriDir\target\release\bundle\msi\"
