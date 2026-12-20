$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 .\status_service.py @args
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    & python .\status_service.py @args
} else {
    Write-Host 'Python 3 was not found. Install it from https://www.python.org/downloads/windows/'
    exit 1
}
