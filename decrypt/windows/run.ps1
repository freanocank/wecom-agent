# Authorized single-account local operation. Never log arguments or child output.
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)
$ErrorActionPreference = 'Stop'
if (-not $env:WECOM_DATA_DIR) { throw 'Select an authorized WECOM_DATA_DIR.' }
$here = $PSScriptRoot
$fk = & "$here\find_key.ps1"
$m = [regex]::Match((($fk | Out-String)), "KEY=([0-9a-f]{32})")
if (-not $m.Success) {
    throw 'Local authorization check failed.'
}
$env:PYTHONUTF8 = "1"
try {
    $m.Groups[1].Value | python -X utf8 "$here\wecom_win.py" @Rest
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    Remove-Variable fk, m -ErrorAction SilentlyContinue
}
