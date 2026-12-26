$ErrorActionPreference = "Stop"
$env:EXECUTOR_HOST = "10.100.152.153"
$env:EXECUTOR_PORT = "8765"
$env:EXECUTOR_PEER = "10.100.152.195"
$env:EXECUTOR_READ_ONLY = "1"
$python = py -3 -c "import sys; print(sys.executable)"
if (!(Get-NetFirewallRule -Name PineacamBoard8765 -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -Name PineacamBoard8765 -DisplayName "Pineacam board TCP 8765" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8765 -InterfaceAlias WLAN -LocalAddress $env:EXECUTOR_HOST -RemoteAddress $env:EXECUTOR_PEER -Program $python -Profile Any | Out-Null
}
Start-Process -FilePath $python -ArgumentList "-X utf8 -u pc_executor_server.py" -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -RedirectStandardOutput "$PSScriptRoot\executor.log" -RedirectStandardError "$PSScriptRoot\executor.err" -PassThru
