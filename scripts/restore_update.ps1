# scripts/restore_update.ps1 — 恢复微信自动更新（block_update.ps1 的逆操作）。
# 删除占位文件、移除 deny ACE、把 .disabled 改回原名。
#Requires -Version 7

$ErrorActionPreference = 'Stop'
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process pwsh -Verb RunAs -ArgumentList '-NoProfile', '-File', $PSCommandPath
    exit
}

$roots = @("$env:ProgramFiles\Tencent\Weixin", "${env:ProgramFiles(x86)}\Tencent\Weixin",
    "$env:ProgramW6432\Tencent\Weixin") | Where-Object { Test-Path $_ } | Select-Object -Unique
if ($env:WXHOOK_EXE) { $roots += Split-Path $env:WXHOOK_EXE }
$verDirs = @()
foreach ($root in $roots) {
    $verDirs += Get-ChildItem $root -Directory |
        Where-Object { $_.Name -match '^\d+(\.\d+){3,}$' }
}
if (-not $verDirs) { Write-Host "未找到微信版本目录"; exit 1 }

foreach ($d in $verDirs) {
    $src = Join-Path $d.FullName 'WeixinUpdate.exe'
    $bak = "$src.disabled"
    if ((Test-Path $src) -and ((Get-Item $src).Length -lt 1MB)) {
        icacls $src /remove:d '*S-1-1-0' | Out-Null
        Remove-Item $src -Force
        Write-Host "$($d.Name): placeholder removed"
    }
    if (Test-Path $bak) {
        Move-Item -Force $bak $src
        Write-Host "$($d.Name): restored WeixinUpdate.exe"
    }
    else {
        Write-Host "$($d.Name): nothing to restore"
    }
}
