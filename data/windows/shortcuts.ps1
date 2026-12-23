# Start Menu shortcut and per-user autostart entry for ASCII Saver.
#
# Invoked by install-windows.sh / uninstall-windows.sh inside MSYS2.
param(
    [Parameter(Mandatory = $true)][ValidateSet('install', 'uninstall')][string]$Action,
    [string]$Python,
    [string]$Script,
    [string]$AppDir,
    [string]$Icon,
    [string]$AutostartCommand,
    [switch]$Autostart,
    [switch]$Shortcut
)
$ErrorActionPreference = 'Stop'
$startMenu = [Environment]::GetFolderPath('Programs')
$shortcutPath = Join-Path $startMenu 'ASCII Saver.lnk'
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$runValue = 'AsciiSaverWatcher'

if ($Action -eq 'install') {
    if ($Shortcut) {
        $shell = New-Object -ComObject WScript.Shell
        $link = $shell.CreateShortcut($shortcutPath)
        $link.TargetPath = $Python
        $link.Arguments = '"' + $Script + '"'
        $link.WorkingDirectory = $AppDir
        if ($Icon) { $link.IconLocation = $Icon }
        $link.Description = 'ASCII Saver screensaver'
        $link.Save()
        Write-Output "shortcut: $shortcutPath"
    }
    if ($Autostart) {
        Set-ItemProperty -Path $runKey -Name $runValue -Value $AutostartCommand
        Write-Output "autostart: $runValue"
    }
}
else {
    Remove-Item -Path $shortcutPath -ErrorAction SilentlyContinue
    Remove-ItemProperty -Path $runKey -Name $runValue -ErrorAction SilentlyContinue
    Write-Output 'shortcut and autostart removed'
}
