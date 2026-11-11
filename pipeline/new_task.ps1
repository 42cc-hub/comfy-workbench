<#
.SYNOPSIS
    Start a new pixiv daily-theme task directory.

.DESCRIPTION
    Creates task/theme<Date>/ with the standard layout and a README skeleton.
    The skeleton mirrors task/_template/README.md and this script's own docstring;
    if you change the layout here, update task/_template/README.md too.

    KEEP THIS FILE UTF-8 *WITH BOM*. Windows PowerShell 5.1 (this host) decodes a
    BOM-less .ps1 as ANSI -- GBK here -- so every non-ASCII literal is corrupted at
    parse time while the script still exits 0. On 2026-09-17 that produced a fully
    mojibake README and also ate a $Source expansion. Command-line arguments are
    unaffected, so the damage is easy to miss: the generated files look fine in a
    directory listing. Re-save with a BOM (EF BB BF) after editing.

    Inside the double-quoted here-string below, a literal markdown backtick must be
    written as TWO backticks. A single backtick is PowerShell's escape character:
    it disappears from the output and turns `$Theme` into the literal text $Theme.

.EXAMPLE
    .\new_task.ps1 -Date 20260917 -Theme "髪飾り" -Slug kamikazari
    .\new_task.ps1 -Date 20260917 -Theme "髪飾り" -Slug kamikazari -Source "dashboard"
#>
param(
    [Parameter(Mandatory)][string]$Date,
    [Parameter(Mandatory)][string]$Theme,
    [Parameter(Mandatory)][string]$Slug,
    [string]$Source = "pixiv 头像 → 数据分析 → pixiv今日出題"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot          # ...\pixiv_publishing
$dir = Join-Path $root "task\theme$Date"

if (Test-Path $dir) { throw "already exists: $dir" }

foreach ($sub in @("", "wf", "candidates", "candidates\offtheme", "preview", "caption", "ps_edit", "upload")) {
    New-Item -ItemType Directory -Force -Path (Join-Path $dir $sub) | Out-Null
}

foreach ($suffix in @("a", "b", "c", "d")) {
    Copy-Item (Join-Path $root "pipeline\workflow_anima_lora.json") `
              (Join-Path $dir "wf\wf_${Slug}_$suffix.json")
}

$readme = @"
# theme$Date — $Theme

> 题目：``$Theme``
> 核实来源：$Source
> **状态：进行中**（发布后回填 ``status.json`` 与作品链接，见下）
> 作品链接：待回填
> 定稿：``candidates/${Slug}_a.png``（多图投稿时列出全部）
> 文案：``caption/caption_final.md``
> 工作流：``wf/``

> **标准结构（2026-09-30 用户定）**：任务根 = 本 ``README.md`` + ``wf/``；投稿单元（单投稿任务就是任务根）
> = ``job.json``（上传信息）+ ``status.json``（状态）+ ``upload/``（**只放最终要上传的图**）。
> 校验与就地标准化：``python -X utf8 ../pipeline/check_tasks.py`` / ``--fix``；结构见根 ``README.md``。

## 题目核查（先做这步）

- [ ] 已在 pixiv 头像 → 数据分析 → 「pixiv今日出题」区块确认当日词
- [ ] **已查清该词的实际含义**（日文网络/服装/梗类词查 pixiv 百科 / 萌娘百科）
      - 实际含义：
      - 画面里**不应**出现的东西：
- [ ] 已把上述"不应出现的东西"写进 negative

> 教训：按字面义直译会整批报废。2026-09-16 把 ``かぼちゃパンツ``（灯笼裤）画成"南瓜道具"，12 张全废。

## 构思与讨论（② 定案记录）

> 目录是**定案之后**才建的（见根 ``README.md`` §② 与坑 13）。这一节记"当时想过什么、人拍了什么板"——
> 对话会丢，决定要留在文件里。

**构思说明**（① 的交付物，原文粘进来）

- 题目读法：
- 核心元素：
- 固定要素怎么穿上去：
- 候选画面：
- 待定项：

**人的决定**

- 定了（哪张 / 哪组）：
- 否掉的与理由：

## 出图 / 修正 / 放大（③④⑤）

- 固定要素（账号一致性）：鲸鱼娘 + 绳缚语言
- 可变要素（本期题目）：
- 角色块：见 ``../../pipeline/prompt_writing.md`` §角色块（换装用换装版）
- 工作流：``wf/wf_${Slug}_{a..d}.json``
- 候选图：``candidates/``；**跑题/废弃批次放** ``candidates/offtheme/``
- 对比图：``preview/``
- 手改稿：``ps_edit/``（走人机协作流程时，**人的原始手改稿必须留档**，见根 ``README.md`` §④）
- 放大：``pipeline/workflow_upscale_4x.json``；交付前降采样回 2×（见根 ``README.md`` §⑤）
- **每出一批都要贴进对话**（``dsh_show_media``），不要只报路径（见根 ``README.md`` §③）

## 采用方案

- 定稿文件：
- 采用理由：
- 放弃的方案与原因（附反例文件名）：

## 合规

- [ ] 投稿页「AI生成作品」= **是**（唯一的申报方式）
- [ ] **图上不叠任何角标/水印**
- [ ] 角色/素材授权已在简介署名（CC BY-NC-SA 等），声明非商业

## 投稿（半自动）

- 标准三件：``job.json``（上传信息，放在**任务根**，不放 ``upload/`` 里）、``status.json``（状态）、``upload/``（只放最终要上传的图）
- 可自动：**图片上传**、标题、说明、设定项、推荐标签与自定义标签（油猴脚本一键配齐，见根 ``README.md`` §⑦）
- 必须人工：装一次油猴脚本、在投稿页**点角标按钮触发**、最后点「投稿」（`submit` 留 `false`）
- 投稿内容全文：``caption/caption_final.md``

## 收尾

- [ ] 清理中间产物（重复对比图、写死路径的一次性脚本、被取代的中间定稿）
- [ ] 反例移入 ``candidates/offtheme/`` 而不是删除
- [ ] 新学到的通用规则写回 ``pipeline/`` 或根 ``README.md``（不要只留在本期）
- [ ] 回填作品链接：``python -X utf8 ..\pipeline\check_tasks.py --set-status . published --artwork <作品id> --note "…"``
- [ ] 收尾跑 ``python -X utf8 ..\pipeline\check_tasks.py``（error 归零）

## 结果

- 发布链接 / 时间：
- 浏览 / 赞 / 收藏：
- 复盘：
"@
$utf8 = New-Object System.Text.UTF8Encoding $false
[System.IO.File]::WriteAllText((Join-Path $dir "README.md"), $readme, $utf8)

$caption = "# 本期投稿内容`n`n> 骨架见 ``../../templates/caption_template.md``；填好后作为投稿依据。`n"
[System.IO.File]::WriteAllText((Join-Path $dir "caption\caption_final.md"), $caption, $utf8)

$status = @"
{
  "schema": 1,
  "status": "design",
  "artwork_ids": [],
  "urls": [],
  "updated_at": "$(Get-Date -Format o)",
  "note": "题目已核实，等构思定案"
}
"@
[System.IO.File]::WriteAllText((Join-Path $dir "status.json"), $status, $utf8)

Get-ChildItem $dir -Recurse | Select-Object -ExpandProperty FullName
