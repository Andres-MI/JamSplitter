# Instala JamSplitter para desarrollo/uso personal en Windows (PowerShell 5.1 o superior).
# Uso: powershell -ExecutionPolicy Bypass -File scripts\install.ps1
# Variable opcional: JAMSPLITTER_VENV=C:\ruta\al\venv (por defecto, .venv en la raíz del repo).
# Es idempotente: se puede ejecutar varias veces.
$ErrorActionPreference = 'Stop'

function Fallo($mensaje) {
    Write-Host "ERROR: $mensaje" -ForegroundColor Red
    exit 1
}

# Ejecuta un programa externo y termina si devuelve un código distinto de 0.
# (En PowerShell 5.1 el texto que un programa nativo escribe en stderr no debe abortar el script.)
function Ejecutar([string]$exe, [string[]]$argumentos) {
    $previo = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & $exe @argumentos } finally { $ErrorActionPreference = $previo }
    if ($LASTEXITCODE -ne 0) { Fallo "Falló el comando: $exe $($argumentos -join ' ')" }
}

$raiz = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if ($env:JAMSPLITTER_VENV) { $venv = $env:JAMSPLITTER_VENV } else { $venv = Join-Path $raiz '.venv' }
$pypi = 'https://pypi.org/simple'
$torchIdx = 'https://download.pytorch.org/whl'

Write-Host "==> Sistema detectado: Windows $env:PROCESSOR_ARCHITECTURE"
if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    Fallo "Arquitectura $env:PROCESSOR_ARCHITECTURE no soportada todavía (solo x86_64)."
}

# Busca Python 3.11 con el lanzador `py`.
$python = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    $ErrorActionPreference = 'Continue'
    $ruta = & py -3.11 -c "import sys; print(sys.executable)" 2>$null
    $codigo = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($codigo -eq 0 -and $ruta) { $python = "$ruta".Trim() }
}
if (-not $python) {
    Fallo ("No se encuentra Python 3.11. Instálalo con:  winget install Python.Python.3.11  " +
           "(o desde https://www.python.org/downloads/windows/ marcando 'py launcher') " +
           "y vuelve a ejecutar este script.")
}
Write-Host "==> Python: $python"

# NVIDIA: nvidia-smi existe y devuelve 0.
$cuda = $false
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    $ErrorActionPreference = 'Continue'
    & nvidia-smi *> $null
    $codigo = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($codigo -eq 0) { $cuda = $true }
}
if ($cuda) {
    $lock = 'windows-x86_64-cuda.txt'
    $indice = "$torchIdx/cu128"
    Write-Host '==> GPU NVIDIA detectada: se instalará PyTorch con CUDA.'
} else {
    $lock = 'windows-x86_64-cpu.txt'
    $indice = "$torchIdx/cpu"
    Write-Host '==> No se detecta una GPU NVIDIA: se instalará PyTorch para CPU.'
}

$venvPython = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path $venvPython)) {
    Write-Host "==> Creando el entorno virtual en $venv"
    Ejecutar $python @('-m', 'venv', $venv)
} else {
    Write-Host "==> El entorno virtual ya existe: $venv"
    $version = & $venvPython -c "import sys; print('%d.%d' % sys.version_info[:2])"
    if ("$version".Trim() -ne '3.11') { Fallo "El entorno $venv no usa Python 3.11. Bórralo y vuelve a ejecutar este script." }
}

Write-Host '==> Actualizando pip'
Ejecutar $venvPython @('-m', 'pip', 'install', '--quiet', '--upgrade', 'pip')

Write-Host "==> Instalando dependencias fijadas (backend\locks\$lock); la primera vez descarga varios cientos de MB"
Ejecutar $venvPython @('-m', 'pip', 'install', '-r', (Join-Path $raiz "backend\locks\$lock"),
                       '--index-url', $indice, '--extra-index-url', $pypi)

Write-Host '==> Instalando JamSplitter'
Ejecutar $venvPython @('-m', 'pip', 'install', '--quiet', '-e', $raiz, '--no-deps')

Write-Host '==> Ejecutando el diagnóstico'
Set-Location $raiz
$ErrorActionPreference = 'Continue'
& $venvPython -m backend.doctor
exit $LASTEXITCODE
