#Requires -Version 5.1
<#
把 dsh-comfy-workbench 挂进 DSH 的 web profile。

默认是**干跑**：只打印将要做的三件事，不动磁盘。
加 -Apply 才真正执行：备份 → junction → 追加 cordis.patch.yml 条目（写入前校验 YAML）。

用法：
  pwsh -File install.ps1              # 干跑
  pwsh -File install.ps1 -Apply       # 真正安装
  pwsh -File install.ps1 -Uninstall   # 卸载（保留备份文件）
#>
param(
    [switch]$Apply,
    [switch]$Uninstall,
    [string]$Profile = (Join-Path $env:USERPROFILE '.dsh\profiles\web'),
    [string]$Source  = $PSScriptRoot
)

$ErrorActionPreference = 'Stop'
$Pkg = 'dsh-comfy-workbench'
$PatchFile = Join-Path $Profile 'cordis.patch.yml'
$LinkPath  = Join-Path $Profile "node_modules\$Pkg"
$Marker    = '- id: comfy-workbench'

if (-not (Test-Path $PatchFile)) { throw "找不到 $PatchFile" }
if (-not (Test-Path (Join-Path $Source 'package.json'))) { throw "源码目录不对：$Source" }

$text = Get-Content $PatchFile -Raw -Encoding UTF8
$installed = $text.Contains($Marker)

# PS 5.1 的 -Encoding UTF8 会写 BOM，配置文件必须无 BOM
function Write-NoBom([string]$Path, [string]$Value) {
    [System.IO.File]::WriteAllText($Path, $Value, (New-Object System.Text.UTF8Encoding($false)))
}

function Show-Plan([string[]]$Lines) { $Lines | ForEach-Object { Write-Host "  • $_" } }

if ($Uninstall) {
    Write-Host "卸载 $Pkg" -ForegroundColor Cyan
    if (-not $Apply) { Show-Plan '移除 patch 条目', '删除 node_modules 下的 junction'; return }
    if ($installed) {
        $lines = $text -split "`r?`n"
        $out = New-Object System.Collections.Generic.List[string]
        for ($i = 0; $i -lt $lines.Length; $i++) {
            if ($lines[$i].Trim() -eq $Marker) {
                # 回退到条目前的注释行（注释以 4 空格缩进且以 # 开头时一并移除）
                while ($out.Count -gt 0 -and $out[$out.Count - 1].Trim().StartsWith('#') -and
                       $out[$out.Count - 1].StartsWith('    ')) { $out.RemoveAt($out.Count - 1) }
                for ($j = $i; $j -lt $lines.Length; $j++) {
                    if ($j -gt $i -and $lines[$j] -match '^\s{4}- ' -and $lines[$j].Trim() -ne $Marker) { $i = $j - 1; break }
                    if ($j -eq $lines.Length - 1) { $i = $j }
                }
                continue
            }
            $out.Add($lines[$i])
        }
        Set-Content -Path $PatchFile -Value ($out -join "`n") -Encoding UTF8
        Write-Host '  已移除 patch 条目（宿主会在文件变化后重载）'
    }
    if (Test-Path $LinkPath) {
        (Get-Item $LinkPath).Delete()
        Write-Host '  已删除 junction'
    }
    return
}

Write-Host "安装 $Pkg" -ForegroundColor Cyan
Write-Host "  源码：$Source"
Write-Host "  目标：$LinkPath"
Write-Host "  配置：$PatchFile"
Show-Plan @(
    '备份 cordis.patch.yml → cordis.patch.yml.bak-<时间戳>',
    '在 node_modules 建指向源码目录的 junction',
    '在 cordis.patch.yml 的 insert 列表追加 comfy-workbench 条目（写入前用 Python 校验 YAML）'
)
if (-not $Apply) { Write-Host "`n（干跑，未改动任何文件；加 -Apply 执行）" -ForegroundColor Yellow; return }

# 1. 备份
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
Copy-Item $PatchFile "$PatchFile.bak-$stamp" -Force
Write-Host "  备份 → $PatchFile.bak-$stamp"

# 2. junction
if (Test-Path $LinkPath) {
    $cur = (Get-Item $LinkPath).Target
    if ($cur -and ($cur -ne $Source)) {
        (Get-Item $LinkPath).Delete()
        New-Item -ItemType Junction -Path $LinkPath -Target $Source | Out-Null
        Write-Host "  已重指 junction → $Source"
    } else { Write-Host '  junction 已存在且指向正确' }
} else {
    New-Item -ItemType Junction -Path $LinkPath -Target $Source | Out-Null
    Write-Host "  已建 junction → $Source"
}

# 3. 写条目（先拼好完整内容，用 Python 校验 YAML 通过才落盘）
function New-Patched([string]$Current) {
    if ($Current.Contains($Marker)) { return $Current }
    $block = @"
    # dsh-comfy-workbench: 把本机 ComfyUI 工作台（127.0.0.1:7185，Flask）接成 agent 工具。
    # 源码 $Source，以 junction 挂进 profile node_modules。
    # 工具：wb_attach / wb_status / wb_handoff / wb_run / wb_finish / wb_say / wb_free。
    # 页面提交 → /internal/pending → 本插件 inject+followup 唤醒绑定会话。
    # 卸载：pwsh -File "$Source\install.ps1" -Uninstall
    - id: comfy-workbench
      name: dsh-comfy-workbench
      config:
        base: 'http://127.0.0.1:7185'

"@
    $anchor = '    # dsh-notebook: DISABLED'
    $idx = $Current.IndexOf($anchor)
    if ($idx -ge 0) { return $Current.Substring(0, $idx) + $block + $Current.Substring($idx) }
    # 没有锚点：追加到第一个 insert 列表的末尾（文件末尾兜底）
    return $Current.TrimEnd() + "`n" + $block
}

$patched = New-Patched $text
$tmp = Join-Path $env:TEMP "cordis-patch-check-$stamp.yml"
Write-NoBom $tmp $patched
$py = 'E:\conda\envs\sdenv\python.exe'
if (Test-Path $py) {
    & $py -c "import sys,yaml; yaml.safe_load(open(sys.argv[1],encoding='utf-8')); print('YAML OK')" $tmp
    if ($LASTEXITCODE -ne 0) { throw 'YAML 校验失败，已放弃写入（原文件未动）' }
}
Write-NoBom $PatchFile $patched
Remove-Item $tmp -Force -ErrorAction SilentlyContinue
Write-Host '  已写入 patch 条目（宿主应热加载；若没生效，重启后端）'
Write-Host "`n验证：新会话里调 wb_attach，应能拿到工作台任务列表。" -ForegroundColor Green
