# Check only the explicitly authorized directory. No directory inventory or process report.
$ErrorActionPreference = 'Stop'
if (-not $env:WECOM_DATA_DIR) { throw 'Select a single WECOM_DATA_DIR first.' }
& "$PSScriptRoot\scope.ps1" -DataPath $env:WECOM_DATA_DIR
& "$PSScriptRoot\scope.ps1" -DataPath (Join-Path $env:WECOM_DATA_DIR 'message.db')
Write-Output 'Current user data scope was verified. No account report was written.'
