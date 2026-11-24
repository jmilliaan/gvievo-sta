# Copies the station's runtime files and secrets from the Windows PC to the Ubuntu station PC, over SSH
# (docs/plans/UBUNTU-HANDOVER-PLAN.md, section 4). Run it on the Windows PC, in an administrator PowerShell, so it
# can read C:\ProgramData\gvi-station\mosquitto\passwd:
#
#   scp gvipc-evo-sta@192.168.2.250:gvievo-sta/scripts/copy-to-ubuntu.ps1 D:\
#   powershell -NoProfile -ExecutionPolicy Bypass -File D:\copy-to-ubuntu.ps1
#
# -Repo      the Windows clone of gvievo-sta. Default: D:\gvievo-sta when the script is in D:\ (a gvievo-sta folder
#            beside the script), else the script's own folder or the one above it, whichever holds app.py
# -Target    the Ubuntu PC (default gvipc-evo-sta@192.168.2.250)
# -NoClones  leave out the gvievo-01\ and VDA5050\ clones
#
# Lands in ~/handover-from-windows/gvi-handover-<time>/ on Ubuntu, folder mode 0700. Nothing is written into the
# Ubuntu repo or /etc: that is a separate step there. Run it again at the cut-over, after the station is stopped,
# so state\ is final. SSH asks for the Ubuntu password up to three times, unless a key is set up.
param(
    [string]$Repo = "",
    [string]$Target = "gvipc-evo-sta@192.168.2.250",
    [switch]$NoClones
)

$ErrorActionPreference = "Stop"

function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }

function Test-Port($address, $port) {
    $client = New-Object Net.Sockets.TcpClient
    try { return $client.ConnectAsync($address, $port).Wait(1000) -and $client.Connected }
    catch { return $false }
    finally { $client.Dispose() }
}

# -- where things are -------------------------------------------------------------------------------------------
if (-not $Repo) {
    # Beside the script (D:\copy-to-ubuntu.ps1 with D:\gvievo-sta), the script's own folder, or the repo above scripts\.
    # At a drive root (D:\) there is no folder above, and Split-Path gives "", which Join-Path refuses: skip it.
    $guesses = @((Join-Path $PSScriptRoot "gvievo-sta"), $PSScriptRoot, (Split-Path -Parent $PSScriptRoot)) |
        Where-Object { $_ }
    $Repo = $guesses | Where-Object { Test-Path (Join-Path $_ "app.py") } | Select-Object -First 1
    if (-not $Repo) { throw "No gvievo-sta clone found beside this script. Say where it is: -Repo D:\path\to\gvievo-sta" }
}
$Repo = (Resolve-Path $Repo).Path
if (-not (Test-Path (Join-Path $Repo "app.py"))) { throw "$Repo has no app.py: not the gvievo-sta clone." }
$secretRoot = "C:\ProgramData\gvi-station"
$tar = Join-Path $env:SystemRoot "System32\tar.exe"   # Windows' own tar, not Git's
$ssh = (Get-Command ssh.exe -ErrorAction Stop).Source
$scp = (Get-Command scp.exe -ErrorAction Stop).Source
Say "Repo:   $Repo"
Say "Target: $Target"

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { Say "Not an administrator prompt: the Mosquitto passwd and log may be unreadable." "Yellow" }

$config = Get-Content (Join-Path $Repo "config.json") -Raw | ConvertFrom-Json
if (Test-Port "127.0.0.1" $config.port) {
    Say "The station is running here (port $($config.port)). state\ is copied as it is now: run this again at the cut-over, after Ctrl+C." "Yellow"
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$name = "gvi-handover-$stamp"
$work = Join-Path $env:TEMP $name
New-Item -ItemType Directory -Path $work | Out-Null
$skipped = @()

try {
    # -- 1. repo runtime files: state\, logs\, and the two clones ---------------------------------------------------
    $items = @("state", "logs")
    if (-not $NoClones) { $items += @("gvievo-01", "VDA5050") }
    $present = @($items | Where-Object { Test-Path (Join-Path $Repo $_) })
    $skipped += @($items | Where-Object { $present -notcontains $_ } | ForEach-Object { "repo\$_ (not there)" })
    if ($present.Count -gt 0) {
        & $tar -czf (Join-Path $work "repo.tgz") -C $Repo @present
        if ($LASTEXITCODE -ne 0) { throw "tar of the repo files failed" }
        Say ("Packed from the repo: " + ($present -join ", "))
    }

    # -- 2. secrets and broker files, kept apart ----------------------------------------------------------------------
    $secrets = Join-Path $work "secrets"
    New-Item -ItemType Directory -Path $secrets | Out-Null
    $wanted = [ordered]@{
        "station-mqtt.json"     = Join-Path $secretRoot "station-mqtt.json"
        "sim-mqtt.json"         = Join-Path $secretRoot "sim-mqtt.json"
        "mosquitto-passwd"      = Join-Path $secretRoot "mosquitto\passwd"
        "mosquitto-acl"         = Join-Path $secretRoot "mosquitto\acl"
        "mosquitto.log"         = Join-Path $secretRoot "mosquitto\mosquitto.log"
        "windows-mosquitto.conf" = "C:\Program Files\mosquitto\mosquitto.conf"
    }
    foreach ($entry in $wanted.GetEnumerator()) {
        if (-not (Test-Path $entry.Value)) { $skipped += "$($entry.Value) (not there)"; continue }
        try { Copy-Item $entry.Value (Join-Path $secrets $entry.Key); Say "Packed $($entry.Value)" }
        catch { $skipped += "$($entry.Value) (cannot read: $($_.Exception.Message))" }
    }

    # -- 3. facts the plan asks for (D4, D6) ---------------------------------------------------------------------------
    $info = @(
        "copied:        $(Get-Date -Format o)"
        "computer:      $env:COMPUTERNAME"
        "time zone:     $((Get-TimeZone).Id) ($((Get-TimeZone).DisplayName))"
        "repo:          $Repo"
        "repo commit:   $(try { & git -C $Repo rev-parse --short HEAD } catch { 'unknown (no git)' })"
        "repo changes:  $(try { @(& git -C $Repo status --short).Count } catch { '?' }) files differ from that commit"
        "mosquitto:     $(try { (& 'C:\Program Files\mosquitto\mosquitto.exe' -h 2>&1 | Select-Object -First 1) } catch { 'unknown' })"
        "service:       $(try { (Get-Service mosquitto).Status } catch { 'not found' })"
        "skipped:"
    ) + @($skipped | ForEach-Object { "  - $_" })
    $info | Set-Content -Path (Join-Path $work "info.txt") -Encoding utf8

    # -- 4. checksums, then send ---------------------------------------------------------------------------------------
    Push-Location $work   # relative paths from here, whatever form %TEMP% takes (it can be a short 8.3 path)
    try {
        $sums = foreach ($file in Get-ChildItem . -Recurse -File) {
            $relative = (Resolve-Path -Relative $file.FullName).Substring(2).Replace("\", "/")   # drop the leading .\
            "$((Get-FileHash $file.FullName -Algorithm SHA256).Hash.ToLower())  $relative"
        }
    } finally { Pop-Location }
    $sums | Set-Content -Path (Join-Path $work "SHA256SUMS") -Encoding ascii

    Say "Sending to ${Target}:handover-from-windows/$name/"
    & $ssh $Target "umask 077 && mkdir -p ~/handover-from-windows && chmod 700 ~/handover-from-windows"
    if ($LASTEXITCODE -ne 0) { throw "ssh to $Target failed" }
    & $scp -r -q $work "${Target}:handover-from-windows/"
    if ($LASTEXITCODE -ne 0) { throw "scp to $Target failed" }
    & $ssh $Target "cd ~/handover-from-windows/$name && chmod -R go-rwx . && sed -i 's/\r$//' SHA256SUMS && sha256sum -c --quiet SHA256SUMS && echo CHECKSUMS-OK"
    if ($LASTEXITCODE -ne 0) { throw "the checksums on $Target do not match: copy again" }

    Say "Done: ~/handover-from-windows/$name/ on the Ubuntu PC, checksums match." "Green"
    if ($skipped.Count) { Say ("Not copied:`n  " + ($skipped -join "`n  ")) "Yellow" }
}
finally {
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue  # it holds passwords
}
