$ErrorActionPreference = 'Stop'
$rkApp = Join-Path $PSScriptRoot 'RK图像编辑器.exe'
if (-not (Test-Path -LiteralPath $rkApp)) { throw '请将整个应用目录解压后再创建快捷方式。' }
$rkDesktop = [Environment]::GetFolderPath('Desktop')
$rkLinkPath = Join-Path $rkDesktop 'RK图像编辑器.lnk'
$rkShell = New-Object -ComObject WScript.Shell
$rkLink = $rkShell.CreateShortcut($rkLinkPath)
$rkLink.TargetPath = $rkApp
$rkLink.WorkingDirectory = $PSScriptRoot
$rkLink.IconLocation = "$rkApp,0"
$rkLink.Description = 'RK图像编辑器：Qwen编辑、超分对比与批处理'
$rkLink.Save()
Write-Output "已创建：$rkLinkPath"
