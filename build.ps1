# Compila o executável. Uso: powershell -ExecutionPolicy Bypass -File build.ps1 [-SemTestes]
param([switch]$SemTestes)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { py -3.14 -m venv .venv; if ($LASTEXITCODE) { py -3 -m venv .venv } }
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $py -m pip install -q --disable-pip-version-check -r requirements-dev.txt
if ($LASTEXITCODE) { throw "Falha ao instalar as dependencias" }
if (-not $SemTestes) { & $py -m pytest -q tests; if ($LASTEXITCODE) { throw "Testes falharam" } }
& $py build_assets\make_assets.py
& $py docs\gerar_ferramentas.py
& $py -m PyInstaller --noconfirm --clean --log-level WARN LoboVideoEditor.spec
if ($LASTEXITCODE) { throw "Falha na compilacao" }
Write-Host "Pronto: dist\LoboVideoEditor\LoboVideoEditor.exe"
