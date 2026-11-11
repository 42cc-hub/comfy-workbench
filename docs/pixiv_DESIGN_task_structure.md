# 生图任务的目录与元数据标准（构思稿 v0.1）

> **这份文档是什么**：一个"生图任务怎么组织磁盘、怎么记状态、怎么和人对齐编号"的标准草案。
> 写给两类读者：① 别的 LLM/AI（请直接读这份，不需要看仓库）；② 以后要照它干活的 agent。
> **状态**：草案，待讨论。事实与提议严格分开标注 —— `[实测]` ＝ 在本机真实跑过、有数字或文件为证；`[提议]` ＝ 还没落地的设计。
> **目标归宿**：讨论定稿后进 `comfyui-image-generation` skill 的 `docs/`，脚本进 skill 的 `scripts/`。

---

## 0. 一句话

**核心是图，不是脚本。** 任务按"期 → 场景 → 图"组织，每张图从**底图**走到**成品**都有稳定编号，人只用编号就能指挥 agent；状态全部落在 `status.json` 这一个机读入口里。

---

## 1. 现状（要被替代的东西）

### 1.1 现在长什么样 `[实测]`

```
agent_work/pixiv_publishing/
  pipeline/                     共享脚本：comfy_run / resharp_batch / list_staged /
                                check_tasks / tidy_published / pixiv_upload_bridge …
  task/<期>/                    一个期＝一个目录
    job.json  description.txt  status.json  README.md
    upload/  candidates/  upscale/  ps/  ps_edit/  wf/  preview/
    canvas_*/  pose_ctrl/  blender/  refs/  final/  user_work/  novel/
    gen_*.py  make_*.py  upscale_*.py  …          ← 每期现写的脚本
  experiments/<topic>/          skill 之外的探针实验
```

- 期名已经很像目标：`{name}_{日期}`，如 `tail_utility`、`vesna_tied0930`、`duo_bedroom_bondage_20260930`、`odette_dancer20261003`。**但格式不统一**（有的没日期，有的日期在中间）。
- 多组投稿：靠**子目录**（`post/`、`post2/`、`p1_belle_vivian/`）各自带 `job.json` + `upload/`。
- 一个期有多个场景时，**场景只活在文件名里**（`s2c3_vody.png`、`s3x_x1_merged.png`…），没有目录、没有清单。

### 1.2 今天（一次会话内）实测暴露的问题 `[实测]`

| # | 问题 | 证据 |
|---|---|---|
| 1 | **每期现写脚本**，同一段逻辑抄二十遍 | 本次会话在 `task/tail_utility/` 里新增 `gen_probes / gen_bases / gen_scenes / gen_simple / gen_s2b / gen_s2_whole / gen_s2_chain / make_*_sheet / make_*_zoom / merge_back …` 20+ 个 `.py` |
| 2 | 发布桥**只认 job.json 同目录与它的 `upload/`** | `pixiv_upload_bridge.py::_safe_path()` 先 `os.path.basename()` 剥掉 `../`，再只在两处找 ⇒ 一期的图必须和它的 job.json 同单元 |
| 3 | 多个投稿组时"哪张图属于哪一期"要靠猜 | 第 1/2/3 组被记在**上一期 job.json 的 note 字符串里**，我据此错过一次；后来靠新建 `post2/` 才补上 |
| 4 | 已发布期残留大量非标准文件 | `check_tasks` 报：`wall_arrest20260925` 74 个、`qingque_mahjong20260927` 351 个、`xiaogong_locker0929` 4 个 |
| 5 | 同义目录并存 | `ps/` 与 `ps_edit/` 两个名字指同一件事 |
| 6 | **模型幻觉**（本次两次） | ① 我据"卡里写的是长发"把角色的**短发**判成"退化"；② 我据"某角色是绿发双尾"的印象把画面里的角色判成"无法确认"。两次都是**用记忆当证据** |
| 7 | 技术坑反复踩 | 忘了 `ImageToMask→SetLatentNoiseMask`（两次）；LoRA 串第二张卡时 CLIP 槽写成 0 ⇒ HTTP 400；mask 与生成尺寸非 8 倍数导致错位；共享 ComfyUI 被别的会话 `/interrupt` 打断 |

### 1.3 现状里值得保留的 `[实测]`

- `status.json`（`status/artwork_ids/urls/updated_at/note/keep`）＋ `job.json`（投稿面）＋ `README.md`（自然语言记录）这套三件套本身是working的。
- `list_staged.py` / `check_tasks.py` / `tidy_published.py` / 发布桥 + 油猴脚本 这条自动化链是好的，**投稿过程确实已经自动化**（标签、上传、设置都由桥喂给脚本，人只点最后一下「投稿」）。
- 闸门（WD14：BLOCK 不看 / REVIEW 可看）这条纪律有效，必须保留。

---

## 2. 设计目标

1. **图是核心**：目录、命名、清单都围绕"这张图"和"人和 agent 怎么指同一张图"。
2. **编号可对话**：任何时刻，人能用 `s2-03` 这种短号唯一定位一张图。
3. **状态有机读入口**：`status.json` 是唯一的自动化入口与检索凭证。
4. **过程自由、结果标准**：制作过程中随便建目录，但**标准件**（成稿/工作流/投稿记录）位置固定、永不被清。
5. **防幻觉**：角色外观与服饰在任务开始时落盘，带**证据路径**；没有证据的只能标"未验证"。
6. **失败要便宜**：agent 出错时不删数据（只清理**已发布期**的中间产物，且白名单外的清理要人点头）。

---

## 3. 三层结构（用户定义）

```
task/{name}_{YYYYMMDD}/         ① 期：一个基本单位，一个目录
  status.json                   机读入口（标准件）
  README.md                     自然语言入口（构思、经验、参数）
  s1_{场景名}/                  ② 场景：一期下可以有多个
  s2_{场景名}/
  uploads_img/                  ③ 图：成稿（标准件）
  uploads_wf/                   标准件
  uploads_job/                  标准件
```

- **期命名**：`{name}_{日期YMD}`，`name` 是人用来称呼的叫法（`tail_utility`、`odette_dancer`）。同一期只有一个人名，机器名另存于 `status.json.task`。
- **场景**：一期下 0..N 个。场景是"一次构图尝试/一个画面"，场景内的图是"这个画面的若干次迭代与若干张成品"。
- **图**：归属某个场景；成品图另在 `uploads_img/` 里有一份（或一份硬链接），以便投稿自动化只盯一个目录。

---

## 4. 命名与编号规范（**本草案最关键的一节**）

### 4.1 期望的对话形态

人想说的：**"用 s2-03"**、**"s2 里第二张"**、**"把 s3-01 的底图重绘一遍"**。
人不该被迫说："这个"、"右上角那张"、"你刚才贴的第二张"。

### 4.2 编号规则 `[提议]`

| 对象 | 形式 | 例 |
|---|---|---|
| 场景 | `s{序号}` | `s1`、`s2`、`s10` |
| 图 | `s{场景}-{两位序号}` | `s2-03` |
| 变体（同图不同参数/种子） | `s{场景}-{序号}{小写字母}` | `s2-03a`、`s2-03b` |
| 全库唯一号（跨期） | `{task}/s{场景}-{序号}` | `tail_utility/s2-03` |

### 4.3 生命周期后缀（图名＝编号＋状态）

对应"底图 → PS修理/重绘 → 定稿 → 成品"：

| 状态 | 后缀 | 含义 |
|---|---|---|
| 底图 | `_base` | 第 1 步产物：人数/关系/姿势/机位/遮挡。**不含**细节 |
| 修/重绘 | `_ps`、`_r{n}`、`_d{nn}` | 人改的稿（`_ps`）、第 n 轮重绘（`_r1`）、某强度的一批（`_d60`） |
| 定稿 | `_final` | 采纳的那一张，后续只做放大 |
| 成品 | `_deliver` | 交付尺寸（本项目＝宽 2000），进 `uploads_img/` |

例：`s2-03_base.png` → `s2-03_ps.png` → `s2-03_r1a.png` → `s2-03_final.png` → `s2-03_deliver.png`
（中间态可以自由命名，但**一旦某张被"采纳"，就必须按上表改出规范名**。）

### 4.4 硬规则 `[提议]`

1. **agent 给用户看的每一张图，必须同时报编号＋磁盘路径**（贴图卡片也带编号）。没有编号的图不允许出现在对话里。
2. **编号一旦分配不再复用**；废弃的图保留编号并标 `dropped`，不回收给新图。
3. **人给的编号是权威**：人说 `s2-03` 就是那一张，agent 若发现编号歧义（同名多文件）必须**先报歧义再动手**，不许自己挑一个。
4. 编号 → 路径的映射**只从 `status.json` 读**，不从文件名猜（文件名是给人看的，清单是给机器看的）。

---

## 5. 标准件（除非用户明确要求，否则**永不被清理**）

| 目录 | 放什么 | 不放什么 |
|---|---|---|
| `uploads_img/` | **成品图**（`*_deliver.png`，交付尺寸） | 底图、中间稿、对照表 |
| `uploads_wf/` | **对应该成品的最终工作流**（能复现那一张的 API 格式 json） | 试错期的 wf、临时改参数的 wf |
| `uploads_job/` | **投稿记录**：`job.json`（标题/标签/设置/文件列表）、`description.txt`、投稿日志与回执（作品 id、URL、时间） | 草稿版 job、与投稿无关的 json |

> 这三个的名字是用户定的，**必须写进 `status.json.dirs`**（即使约定俗成也写出来，便于脚本与人核对）。

### 5.1 ⚠ 与现有发布桥的冲突（**需要决定的第一个技术问题**）`[实测]`

现在的桥在 `job.json` 同级目录与 `<jobdir>/upload/` 里找图。若按上表把 `job.json` 放 `uploads_job/`、图放 `uploads_img/`，桥**找不到图**。三个选项：

- **A. 改桥**：`job.json` 增加 `"imgDir": "../uploads_img"`，`_safe_path()` 认它（改动约 3 行）。最贴合本草案。
- **B. 每组一个子目录**：`uploads_job/g1/{job.json, upload/}`，图放 `g1/upload/`。零改代码，但 `uploads_img/` 就名不副实了。
- **C. 保留旧布局**：`job.json` 在期根，图在 `upload/`。与草案冲突，但兼容现存 32 期。

（我倾向 A；B 是"今天就得能用"的退路。）

---

## 6. `status.json` 契约 v2 `[提议]`

```jsonc
{
  "schema": 2,
  "task": "tail_utility",              // ＝目录名
  "title": "尾巴的妙用",                // 人称呼这一期的叫法
  "created": "2026-10-05",
  "status": "producing",               // design|producing|ready|publishing|published|dropped
  "phase": "结构修正",                  // 对应四步流水线，写给人看

  "dirs": {                            // 标准件路径（约定俗成也要写出来）
    "img": "uploads_img", "wf": "uploads_wf", "job": "uploads_job",
    "art": "art", "preview": "preview", "ps": "ps"
  },

  "characters": [                      // ★ 防幻觉：人物基础外观与服饰
    {
      "name": "奥黛塔",
      "jp_tag": "オデット",             // pixiv 用的日文正名（池子实测 1123）
      "lora": "character/odette_anima_v1.safetensors",
      "trigger": "odettegenshin",
      "canon": "齐颌短发；脑后蓝色缎带结；左侧白蓝羽翼状大发饰；紫瞳；蓝色抹胸芭蕾裙；白裤袜",
      "evidence": "models/loras/character/odette_anima_v1.mp4 抽帧 → preview/lora_odette_frame0.png",
      "prompt_do": ["odettegenshin", "strapless blue ballet dress", "white pantyhose", "hair ornament"],
      "prompt_dont": ["long hair", "（负向）short hair / bob cut"]   // 后者会对抗正典
    }
  ],

  "scenes": [
    {
      "key": "s2", "name": "人鱼与芭蕾（床上）", "note": "两变体：(a)尾缠腿 (b)腿夹尾",
      "images": [
        {"id": "s2-01", "variant": "a", "state": "final",   "path": "s2_人鱼与芭蕾/s2-01_final.png", "size": [1800, 1232], "gate": "REVIEW"},
        {"id": "s2-02", "variant": "b", "state": "deliver", "path": "uploads_img/s2-02_deliver.png",  "size": [2000, 1368], "gate": "REVIEW", "group": "g2"}
      ]
    }
  ],

  "groups": [                          // ★ 多组投稿
    {
      "key": "g2", "job": "uploads_job/g2/job.json", "id": "tail_utility_bed-v1",
      "title": "【原神】尾巴的妙用・床上两幕",
      "images": ["s3-01", "s2-02"], "n": 2, "submit": false,
      "status": "staged",              // staged|publishing|published|aborted
      "artwork_ids": [], "urls": [], "published_at": null
    }
  ],

  "picks": [                           // ★ 人机对齐：谁在几张里挑了哪张
    {"at": "2026-10-06T01:10", "of": ["s2-03a", "s2-03b", "s2-03c"], "chose": "s2-03a", "by": "user"}
  ],

  "standards": {                       // ★ 原藏在 pipeline 脚本里的口径，改成显式声明
    "delivery_width": 2000, "dims_multiple_of": 8, "tag_budget": 10, "tag_budget_note": "含 pixiv 自动 R-18 ⇒ 自定义上限 9",
    "gate": {"block": "不看也不展示", "review": "可看"}, "engine": "waiANIMA_v10Base10",
    "upscale": "4x-AnimeSharp → Lanczos", "bridge_port": 8790, "one_render_at_a_time": true
  },

  "keep": ["canvas_s2_varb_chars/**", "ps/s2c3_vody_ps.png"],   // 标准件之外要保的
  "known_gaps": ["s3-01 的角色身份未目视确认"],
  "log": [{"t": "2026-10-06T01:31", "event": "published g1", "ids": ["150522125"]}],
  "updated_at": "2026-10-06T02:00:00+08:00",
  "note": "一句话现状：上次做到哪、下一步是什么"
}
```

**写入纪律** `[提议]`：`status.json` 由模板脚本读写，**人不手改**；脚本必须保证"磁盘实况 ↔ 清单"一致（`check_status` 能报差）。

---

## 7. 图的四段生命周期（对应四步流水线）

| 段 | 产物 | 状态后缀 | 这一步只允许关心 | 出口条件 |
|---|---|---|---|---|
| 1 底图 | 人数/关系/姿势/机位/遮挡 | `_base` | 结构是否正确 | 人认可结构 |
| 2 修/重绘 | PS 手改 + 局部重绘 | `_ps` `_r{n}` | 细节与材质 | 人**采纳**某一张 |
| 3 定稿 | 唯一的那张 | `_final` | 不再改内容 | 定稿冻结 |
| 4 成品 | 交付尺寸 | `_deliver` | 只做放大/锐化 | 进 `uploads_img/` |

**一个反复被验证的口径** `[实测]`：**形状由人定、材质交给重绘** —— 人在画布上画粗糙的色块/线条（猫耳、尾巴、绳），再用 **0.4–0.6 的局部重绘** 把它们渲染成真东西；且**新元素必须写进提示词**，否则被当噪点洗掉。

---

## 8. 清理规则 `[提议]`

- **只对已发布的期做清理**；未发布期一律不动。
- **永不清理**：`status.json`、`README.md`、`uploads_img/`、`uploads_wf/`、`uploads_job/`、`keep[]` 命中的路径。
- **默认清理**（投稿完成后）：`blender/`、`pose_ctrl/`、`probe*/`、`ps/`、`canvas_*/`、`art/`（候选）、`preview/`、`__pycache__/`、桥的日志、一次性脚本。
  > 用户明确要求：**"其它的 blender、openpose、probe、ps、canvas 等中间内容在投稿后的清理工作中不予保留"**；需要留的用 `keep[]` 点名。
- 清理**先 dry-run 出清单给人看**，再执行；删除操作永远要人点头。

---

## 9. 防幻觉机制（本次会话两次翻车的直接对策）`[实测]`

**机制一句话：事实只从文件来，不从记忆来。**

1. **任务开始就落盘人物档案**（→ `status.json.characters[]` ＋ README 的一节）：外观、服饰、发色发型、签名配饰、LoRA 路径、触发词、**证据路径**。
2. **canon 必须带证据**：证据可以是卡的元数据、卡的预览抽帧、或已发布作品。**没证据的写进 `known_gaps`，不许当事实用。**
3. **prompt_do / prompt_dont**：把"写什么/别写什么"一起记住（例：奥黛塔别写 `long hair`，负向别写 `short hair` —— 那是在对抗正典）。
4. **每轮开工的读取边界**：只读 `status.json` ＋ README 的「现状/下一步」两节。**不许凭记忆复述人物设定、标签池、尺寸、mask 数字**；要说就必须指到证据文件，或当场重测。
5. **数字要么带对照，要么标未验证**：mask/合成的"没动过"这类断言，必须给出对照实验或阈值口径 —— 本次会话里 `max diff` 这个指标就被证明没有区分力（`>0` 到处都是）。

---

## 10. 与现状的差异 / 迁移路径 `[提议]`

| 项 | 现状 | 目标 | 迁移成本 |
|---|---|---|---|
| 期命名 | 不统一 | `{name}_{YMD}` | 已发布期**不改名**（否则断链），新期照新规 |
| 场景 | 只活在文件名 | 场景目录 `s{n}_{名}/` | 新期适用；旧期靠 `status.json.scenes[]` 虚拟化 |
| 成品目录 | `upload/` | `uploads_img/` | 需同步改桥与 `job.json` 的 `imgDir`（见 §5.1） |
| 投稿配置 | 每单元一份 `job.json` | 同左（位置改为 `uploads_job/{g}/job.json`） | 需改桥 |
| 状态 | `status.json` 只有期级 id | `status.json v2`（scenes/images/groups/picks） | 写一个 `upgrade_status.py` 从磁盘扫描生成 |
| 每期脚本 | 20+ 个一次性 `.py` | skill 里 5 个入口 ＋ 数据化 recipe | 逐步收敛，不追历史 |
| 编号 | 无规范 | `s{n}-{nn}{后缀}` | 新期适用 |

---

## 11. 待讨论的开放问题（**请别的 AI 重点看这一节**）

1. **标准件与桥的冲突**（§5.1）：改桥认 `imgDir`，还是把 `uploads_img/` 做成 `uploads_job/{g}/upload/` 的别名/硬链接？哪种对"投稿自动化只盯一个目录"更稳？
2. **场景要不要真实目录**：目录化 → "图跟着场景组织"直观，但制作过程自由时容易半途改名；虚拟化（只在 `status.json` 里）→ 磁盘干净，但人和 agent 都得靠清单找图。**是否两全：目录可选，编号强制？**
3. **`status.json` 是"真相"还是"索引"**：若它是唯一真相，会不会和磁盘实况漂移？若它可由扫描重建，那谁负责写、并发（人＋agent）怎么合？
4. **编号的唯一性范围**：单期唯一（`s2-03`）够用吗？如果人同时在看两期的图，是否需要全局号（`tail_utility/s2-03`）？贴图时是否两者都显示？
5. **`picks[]` 要不要成为一等公民**：把"agent 出 N 张 → 人挑 1 张"记成结构化事件（含被淘汰的编号），好处是可回溯"为什么选它"；代价是清单变长。值得吗？
6. **清理的边界**：已发布期的中间产物是**删除**还是**移到归档目录**（磁盘 vs 可回溯）？`keep[]` 用 glob 是否够？
7. **"过程自由"与"可复现"的矛盾**：过程目录自由 ⇒ 复现时找不到用的哪张底图。是否要求**每张采纳稿在 `status.json` 里记一条来源链**（`derived_from`）？
8. **标准件是否该带版本**：`uploads_wf/` 里同一个成品的 wf 如果后来修过（换采样器/参数），是覆盖还是加版本号？

---

## 12. 一页速查（给干活的 agent）

```
开工：读 status.json（characters/dirs/standards）＋ README「现状/下一步」
     没有人物档案就先建（canon 必须带 evidence 路径）
指图：只用编号 s{n}-{nn}；贴图必带编号＋路径
改图：状态后缀 _base → _ps/_r{n} → _final → _deliver
投稿：每个 group 一个 job.json；桥起于投稿、投完即停；回填 groups[].artwork_ids
清理：只清已发布期；标准件与 keep 永不删；删前 dry-run 给人看
说话：数字要么带对照，要么标"未验证"；不许用记忆当证据
```
