# Build TunnelBee.exe on Windows (PowerShell):
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

$py = if ($env:PYTHON) { $env:PYTHON } else { "py" }
$version = & $py -c "import sys; sys.path.insert(0, 'src'); import tunnel_bee; print(tunnel_bee.__version__)"

Remove-Item -Recurse -Force build, dist, .venv-build -ErrorAction SilentlyContinue
& $py -m venv .venv-build
& .\.venv-build\Scripts\python.exe -m pip install -q --upgrade pip
& .\.venv-build\Scripts\python.exe -m pip install -q . pyinstaller
& .\.venv-build\Scripts\pyinstaller.exe packaging\tunnel-bee.spec --noconfirm --distpath dist --workpath build

$out = "dist\TunnelBee-$version-windows-x64.exe"
Move-Item dist\TunnelBee.exe $out -Force
Write-Host "Built $out"
