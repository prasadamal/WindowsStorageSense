# A shared folder on this machine, reached as Z: through smbproxy.py so it can be made to go dead.
$ErrorActionPreference = 'Stop'
$t = 'D:\t'; if (-not (Test-Path 'D:\')) { $t = 'C:\t' }
$flag = Join-Path $env:RUNNER_TEMP 'frozen'
New-Item -ItemType Directory -Force "$t\share\photos", "$t\share\video", 'C:\files\small', 'C:\files\other', 'C:\links' | Out-Null
1..60 | ForEach-Object { Set-Content "$t\share\photos\a$_.txt" ('x' * 2000); Set-Content "C:\files\small\b$_.txt" 'hello'; Set-Content "C:\files\other\c$_.txt" 'hello' }
New-SmbShare -Name dead -Path "$t\share" -FullAccess Everyone | Out-Null
Start-Process python -ArgumentList (Join-Path $PSScriptRoot 'smbproxy.py'), $flag -WindowStyle Hidden
Start-Sleep 2
New-SmbMapping -LocalPath 'Z:' -RemotePath '\\127.0.0.1\dead' -TcpPort 8445 | Out-Host
Get-ChildItem Z:\ | Out-Host
New-Item -ItemType SymbolicLink -Path 'C:\links\to-share' -Target '\\127.0.0.1\dead\photos' -ErrorAction Continue | Out-Host
"FLAG=$flag" | Out-File $env:GITHUB_ENV -Append
"SHARE=$t\share" | Out-File $env:GITHUB_ENV -Append
