$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:EXECUTOR_PEER = '10.100.152.195'
$env:EXECUTOR_READ_ONLY = '0'
$env:PYTHONUTF8 = '1'
$stamp = Get-Date -Format yyyyMMdd_HHmmss
& 'C:\Users\34542\AppData\Local\Programs\Python\Python313\python.exe' -u pc_executor_server.py 1> "executor_$stamp.log" 2> "executor_$stamp.err"
exit $LASTEXITCODE
