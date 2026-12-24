# The helper must run outside bundled Python so Inno can replace the runtime.
param(
  [Parameter(Mandatory=$true)][int]$ParentId,
  [Parameter(Mandatory=$true)][string]$Root,
  [Parameter(Mandatory=$true)][string]$Installer,
  [Parameter(Mandatory=$true)][string]$ExpectedHash,
  [Parameter(Mandatory=$true)][string]$Version,
  [Parameter(Mandatory=$true)][string]$State,
  [switch]$Restart
)
$ErrorActionPreference = 'Stop'
$log = Join-Path $State 'updater.log'
try {
    $parent = Get-Process -Id $ParentId -ErrorAction SilentlyContinue
    if ($parent -and !$parent.WaitForExit(120000)) { throw 'Application is still running.' }
    if ((Get-FileHash -LiteralPath $Installer -Algorithm SHA256).Hash -ne $ExpectedHash) {
        throw 'Installer checksum mismatch.'
    }
    $arguments = '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /NORESTARTAPPLICATIONS /ASCIIUPDATE /DIR="' + $Root + '"'
    $setup = Start-Process -FilePath $Installer -ArgumentList $arguments -PassThru
    $setup.WaitForExit()
    if ($setup.ExitCode -ne 0) { throw "Installer exit code $($setup.ExitCode)" }
    $installed = (Get-Content -LiteralPath (Join-Path $Root 'app\VERSION') -Raw).Trim()
    if ($installed -ne $Version) { throw 'Installed version did not change.' }
    Remove-Item -LiteralPath (Join-Path $State 'apply-failed') -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Join-Path $State 'pending.json') -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $Installer -Force -ErrorAction SilentlyContinue
    Add-Content -LiteralPath $log -Value "Installed $Version" -Encoding UTF8
} catch {
    Add-Content -LiteralPath $log -Value "Update failed: $_" -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $State 'apply-failed') -Value $Version -Encoding ASCII
    exit 1
} finally {
    if ($Restart) {
        Start-Process -FilePath (Join-Path $Root 'bin\pythonw.exe') -ArgumentList ('"' + (Join-Path $Root 'app\settings.py') + '"') -WorkingDirectory $Root
    }
}
