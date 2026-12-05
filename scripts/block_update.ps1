# scripts/block_update.ps1 — 管理员权限禁用微信升级器（改名 + 占位 + deny 写入）。
# 服务启动时 wxhook/updateblock.py 默认执行同样逻辑，但普通权限对 Program Files 无效；
# 本脚本以管理员跑一次后，服务启动扫描即显示 already blocked（占位小文件在位）。
# 恢复：以管理员运行 scripts/restore_update.ps1。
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
    if ((Test-Path $src) -and ((Get-Item $src).Length -ge 1MB)) {
        Move-Item -Force $src "$src.disabled"
        Write-Host "$($d.Name): renamed -> WeixinUpdate.exe.disabled"
    }
    if (-not (Test-Path $src)) {
        Set-Content -Path $src -Value 'wechat update blocked by wxhook' -NoNewline
        icacls $src /deny '*S-1-1-0:(W)' | Out-Null
        Write-Host "$($d.Name): placeholder created + deny write"
    }
    elseif ((Get-Item $src).Length -lt 1MB) {
        Write-Host "$($d.Name): already blocked"
    }
}
Write-Host "`n完成。恢复更新：以管理员运行 scripts/restore_update.ps1"
