$p=(Get-NetTCPConnection -LocalPort 8317 -State Listen -ErrorAction SilentlyContinue).OwningProcess; if($p){Stop-Process -Id $p -Force}
$root=Split-Path $PSScriptRoot; Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine="cmd /c cd /d `"$root`" && .venv\Scripts\python.exe server.py > data\server.log 2>&1"} | Out-Null
