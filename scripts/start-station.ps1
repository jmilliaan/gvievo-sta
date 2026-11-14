# Starts the station: checks the network, starts the Mosquitto service if it is stopped, then runs app.py.
# Run it through start-station.cmd (double-click, or type start-station in this folder).
# -CheckOnly reports what it finds and starts nothing.
param([switch]$CheckOnly)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)  # the repo root: this script is in scripts/
Set-Location $here
$config = Get-Content (Join-Path $here "config.json") -Raw | ConvertFrom-Json
$calling = $config.calling
$useBroker = $calling -and $calling.enabled -and $calling.mqtt.enabled

function Test-Port($address, $port) {
    $client = New-Object Net.Sockets.TcpClient
    try { return $client.ConnectAsync($address, $port).Wait(1000) -and $client.Connected }
    catch { return $false }
    finally { $client.Dispose() }
}

function Stop-With($message) {
    Write-Host "NOT STARTED: $message" -ForegroundColor Red
    exit 1
}

# 1. The app's own port: a second copy would turn one press into two trips.
$appHost = if ($config.host -eq "0.0.0.0") { "127.0.0.1" } else { $config.host }
if (Test-Port $appHost $config.port) { Stop-With "something already answers on ${appHost}:$($config.port). The station is probably running already." }
Write-Host "App port $($config.port): free"

if ($useBroker) {
    $brokerHost = $calling.mqtt.host
    $brokerPort = $calling.mqtt.port

    # 2. Mosquitto binds to this address, and stops at once if the PC doesn't have it yet.
    $hasAddress = Get-NetIPAddress -IPAddress $brokerHost -ErrorAction SilentlyContinue |
        Where-Object { $_.AddressState -eq "Preferred" }
    if (-not $hasAddress) { Stop-With "this PC does not have $brokerHost yet. Check the Ethernet cable and the switch, then try again." }
    Write-Host "Address ${brokerHost}: present"

    # 3. The broker.
    if (Test-Port $brokerHost $brokerPort) {
        Write-Host "Broker ${brokerHost}:${brokerPort}: running"
    } elseif ($CheckOnly) {
        Write-Host "Broker ${brokerHost}:${brokerPort}: NOT running (service $((Get-Service mosquitto).Status))" -ForegroundColor Yellow
    } else {
        Write-Host "Broker not running. Starting the Mosquitto service: Windows asks for administrator approval."
        try {
            Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden `
                -ArgumentList "-NoProfile", "-Command", "Start-Service mosquitto"
        } catch {
            Stop-With "the Mosquitto service was not started (administrator approval refused?)."
        }
        $deadline = (Get-Date).AddSeconds(10)
        while (-not (Test-Port $brokerHost $brokerPort) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
        if (-not (Test-Port $brokerHost $brokerPort)) {
            Stop-With "Mosquitto did not start. Its log: C:\ProgramData\gvi-station\mosquitto\mosquitto.log"
        }
        Write-Host "Broker ${brokerHost}:${brokerPort}: running"
    }
} else {
    Write-Host "MQTT is off in config.json: no broker needed"
}

if ($CheckOnly) { Write-Host "Check only: nothing started."; exit 0 }

# 4. The station, in this window. Close it with Ctrl+C so the LEDs are switched off first.
Write-Host "Starting the station. Stop it with Ctrl+C."
& python3.11 (Join-Path $here "app.py")
exit $LASTEXITCODE
