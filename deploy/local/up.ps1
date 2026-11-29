<#
.SYNOPSIS
  Run WHICH WAY locally in Docker (release configuration) instead of the remote server.

.DESCRIPTION
  Uses compose.release.yaml + compose.local.yaml with project name which-way-local.
  First run: creates .env.local and the operator htpasswd (random password saved to secrets/operator-password.txt),
  builds the images, starts backend and frontend, seeds the training incident and prints the URLs.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File deploy\local\up.ps1            # local only, http://127.0.0.1:8080
  powershell -ExecutionPolicy Bypass -File deploy\local\up.ps1 -Public    # plus a public https://*.trycloudflare.com URL
  powershell -ExecutionPolicy Bypass -File deploy\local\up.ps1 -Down      # stop (data volumes are kept)
  powershell -ExecutionPolicy Bypass -File deploy\local\up.ps1 -Historical  # existing stack: also seed the EMSR435 replay once
#>
param([switch]$Public, [switch]$Down, [switch]$NoBuild, [switch]$Historical)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location $root

function Invoke-Docker {
    & docker @args
    if ($LASTEXITCODE -ne 0) { throw "docker $($args -join ' ') failed with exit code $LASTEXITCODE" }
}
# Value of NAME=value from .env.local: the first matching line, trimmed, without surrounding quotes ('' if absent).
function Get-EnvLocalValue([string]$Name) {
    $line = Get-Content '.env.local' | Where-Object { $_ -match "^$Name=" } | Select-Object -First 1
    if (-not $line) { return '' }
    return ($line.Substring($Name.Length + 1).Trim() -replace '^([''"])(.*)\1$', '$2').Trim()
}
$compose = @('compose', '--env-file', '.env.local', '-f', 'compose.release.yaml', '-f', 'compose.local.yaml', '-p', 'which-way-local')

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker is not installed or not on PATH.' }
& docker info --format '{{.OSType}}' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Docker engine is not running. Start Docker Desktop (Linux containers).' }

if (-not (Test-Path '.env.local')) { Copy-Item '.env.local.example' '.env.local'; Write-Host 'Created .env.local' }

# Containers on some hosts reach the internet only through Docker Desktop's proxy. Use compose.proxy.yaml then.
$proxy = Get-EnvLocalValue 'WHICH_WAY_OUTBOUND_PROXY'
if (-not $proxy) { $proxy = (& docker info --format '{{.HTTPSProxy}}' | Out-String).Trim() }
if ($proxy) {
    if ($proxy -notmatch '://') { $proxy = "http://$proxy" }
    $env:WHICH_WAY_OUTBOUND_PROXY = $proxy
    $compose = @('compose', '--env-file', '.env.local', '-f', 'compose.release.yaml', '-f', 'compose.local.yaml', '-f', 'compose.proxy.yaml', '-p', 'which-way-local')
    Write-Host "Outbound proxy for containers: $proxy (compose.proxy.yaml)"
}

if ($Down) {
    Invoke-Docker @compose --profile public down
    Write-Host 'Stopped. Volumes kept (add -v to docker compose down to delete data).'
    return
}

$htpasswd = Join-Path $root 'secrets\operator.htpasswd'
if (-not (Test-Path $htpasswd)) {
    New-Item -ItemType Directory -Force (Join-Path $root 'secrets') | Out-Null
    $password = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 20 | ForEach-Object { [char]$_ })
    $line = (& docker run --rm httpd:2.4.62-alpine htpasswd -nbB operator $password | Where-Object { $_ }) -join ''
    if ($LASTEXITCODE -ne 0 -or -not $line.StartsWith('operator:')) { throw 'Could not create the operator htpasswd.' }
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($htpasswd, "$line`n", $utf8)
    [System.IO.File]::WriteAllText((Join-Path $root 'secrets\operator-password.txt'), "operator`n$password`n", $utf8)
    Write-Host 'Created operator login. User: operator. Password saved in secrets\operator-password.txt'
}

Invoke-Docker @compose config --quiet
if (-not $NoBuild) { Invoke-Docker @compose build backend frontend }
Invoke-Docker @compose up --detach --wait --wait-timeout 120 backend frontend
Invoke-Docker @compose run --rm seed
# A stack seeded before the historical scenario existed already has the demo, so seed EMSR435 explicitly (run once).
if ($Historical) { Invoke-Docker @compose run --rm seed python /seed/seed_demo.py http://backend:8000 --historical }

$port = Get-EnvLocalValue 'WHICH_WAY_FRONTEND_PORT'
if (-not $port) { $port = '8080' }
Write-Host ''
Write-Host "Citizen:  http://127.0.0.1:$port/"
Write-Host "Demo:     http://127.0.0.1:$port/demo"
Write-Host "Operator: http://127.0.0.1:$port/operator  (login from secrets\operator-password.txt)"

if ($Public) {
    Invoke-Docker @compose --profile public up --detach tunnel
    $url = $null
    for ($i = 0; $i -lt 30 -and -not $url; $i++) {
        Start-Sleep -Seconds 2
        $logs = (& docker @compose --profile public logs tunnel) -join "`n"
        $match = [regex]::Match($logs, 'https://[a-z0-9-]+\.trycloudflare\.com')
        if ($match.Success) { $url = $match.Value }
    }
    if ($url) { Write-Host "Public:   $url  (changes on every tunnel restart)" }
    else { Write-Host 'Tunnel started, but no URL yet. Check: docker compose ... logs tunnel' }
}
