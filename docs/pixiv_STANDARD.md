# pixiv_publishing 特化标准（v0.3）

> **通用层在哪**：`comfyui-image-generation` skill 的 `references/project_management.md`
> （对象模型、编号、生命周期、操作原语、GC、读取边界 —— 那份是跨项目不变的）。
> **这份只写本工作区特有的东西**：投稿面契约、发布桥、标签口径、闸门、尺寸、角色档案、清理与边界。
> **状态**：v0.3 定稿候选。取代 `DESIGN_task_structure.md`（v0.1 草案）与 ChatGPT 的 v0.2 设计稿；
> 两份旧稿保留在原处备查，但**以本文件为准**。

---

## 0. 定位

- 账号：`42cc`（pixiv `users/111005094`），母题＝绳缚，主力角色＝鲸鱼娘（自家 CC BY-NC-SA 授权）＋原神系。
- 工作区：`G:\ComfyUI_new\agent_work\pixiv_publishing\`（**只在 `agent_work\` 里干活**，见 §13）。
- agent 做**除最后点「投稿」以外**的全部工作；`submit` 永远先写 `false`。

---

## 1. 目录映射（通用骨架 → 本工作区）

| 通用 | 本工作区实际 | 现状 |
|---|---|---|
| `task/{name}_{YYYYMMDD}/` | 同 | ✅ 已在用（但历史期名格式不统一，**已发布的不改名**，只记偏差） |
| `art/s{n}/s{n}-{nn}/` | `art/`（历史叫 `candidates/`＋`upscale/`＋`ps/`） | ⚠ 待迁移，见 §14 |
| `work/`（人可达往返件） | 历史散在 `ps/`、`ps_edit/`、`canvas_*/` | ⚠ `ps/` 与 `ps_edit/` 是**同义目录**，标准里只留 `ps/` |
| `.runtime/` | 历史散在 `wf/`、`preview/`、`blender/`、`pose_ctrl/` | ⚠ 待迁移 |
| `uploads_img/` | 历史叫 `upload/` | ⚠ 待迁移（**注意桥的约束**，§4） |
| `uploads_wf/` | 历史叫 `wf/`（混了试错与最终） | ⚠ 待迁移 |
| `uploads_job/` | 历史是期根 `job.json`（单组）或 `post*/`、`p1_*` 子目录（多组） | ⚠ 待迁移 |
| `references/` `evidence/` | 历史叫 `refs/`，无 `evidence/` | ⚠ 待迁移 |

**迁移原则**：新期一律照标准建；**历史期只做"加 status.json v3 ＋ 补标准件目录"的最小改动**，
不做大规模搬家（已发布期的路径被 README/会话记录引用）。偏差写进 `status.json.known_gaps`。

---

## 2. `job.json` 契约（投稿面，一个组一份）

| 字段 | 必需 | 说明 |
|---|---|---|
| `id` | ✓ | 全局唯一，形态 `{task}-{group}-v{n}`，例 `tail_utility_bed-v1` |
| `type` | | `illust`（默认）/ `novel` |
| `note` | ✓ | 给人和 agent 看的：这期是什么、制作链、闸门结论、标签池实测 |
| `files[]` | ✓ | `[{name, filename}]`；`name` 给人看、`filename` 是**相对本组目录**的文件名（**不许写 `../`**，桥会剥掉） |
| `title` | ✓ | 作品标题 |
| `descriptionFile` | | 简介文件名（可 0 字节 = 留空，用户定过） |
| `imgDir` | | **本工作区扩展**：图所在目录（相对本组目录）；不给则默认同目录与 `upload/` |
| `settings` | ✓ | `ageLimit/sexualContent/aiGenerated/visibility/comments/allowBookmark/original` |
| `tags` | ✓ | `{recommended:[], custom:[]}` |
| `submit` | ✓ | **恒为 `false`**，最后一下由人点 |

**设置基线**（本账号 R-18 内容）：`R-18` ＋ 性的表现`有` ＋ AI生成作品`是` ＋ 原创作品**不勾**（第三方 IP）。

---

## 3. 标签口径

- **上限**：pixiv 标签共 **10 格**，其中 `R-18` 由系统自动占 1 格 ⇒ **自定义上限 9 个**。
  （实测教训：`AI生成` 会因 R-18 占格而被顶掉；`宵宮`/`宵宫` 会合并成一格。）
- **recommended vs custom**：`recommended` ＝ 脚本点 pixiv 推荐列表能直接命中的；`custom` ＝ 手工注入的。两者最终都是标签。
- **取名规矩**：角色一律取**日文正名**（池子大得多），中文写法只作备查。本机实测（2026-10-06）：

  | 日文 | 池子 | 中文 | 池子 |
  |---|---|---|---|
  | `綺良々` | 3000 | 绮良良 | 605 |
  | `千織` | 1714 | 千织 | 203 |
  | `オデット` | 1123 | — | — |
  | `ヴォジャニーツァ` | 850 | 沃雅妮莎 | 221 |
  | `尻尾` | 20579 | `しっぽ` 15914 | |

  常用大池：`百合` 316331、`AIイラスト` 472790、`人魚` 45593、`拘束` 16298、`緊縛` 4162、`束縛` 1266、`猿轡` 2173。
- **定名前必须实测**：`pipeline\probe_tag_count.py "タグ" …`（**不许凭印象说"这个池子大"**）。

### 3.1 人名定名流程（2026-11-12 用户定，**五步 0–4**；从哪起手决定成败）

> 片假名音译不可靠（同音多解 + 日文吞字/变调），**不许自己音译**。

**先查固定资产（2026-11-12 起，省掉重复核实）**：`tm.py char-tag search <中/英/日/别名>` ——
命中 `已核-用户` / `已核-证据` 就直接用（`get` 看 evidence 出处）；**没命中才走下面五步**，核完 `add`（最多到 `已核-证据`），
用户确认后 `verify` 升 `已核-用户`。库在 `characters/char_tags.json`，**只由 `char-tag` 接口写，不手改**；
`search` 默认不返回 `待核`（只有计数、身份未确认），要看加 `--include-pending`；发布前检查可挂 `search --require`（无已核命中退出码 1）。
`--json` 统一信封 `{action, …}`（`search`→`hits[]`、`get/add/update/verify`→`row`、`list`→`count+rows[]`）；
检索是字段子串匹配且**包含 `alt`/`evidence`** —— IP 用完整写法或 `list --ip`，简称（如 `ゼンゼロ`）只命中 alt/evidence 里的文本。
**`publish check` 会追加非阻断提示** `char_tag_warnings[]`（2026-11-12）：命中 `待核` → 身份未确认、写法在 `alt` 的 `✗` 反例里 → 建议正名，这两类**逐条**报；查不到 → `unknown` 只在 JSON 留明细（带 `kind`），人读输出折叠成一行 `notice: N 个写法库中未收录（…）`（真实期里未收录几乎全是场景/技法词，逐条会把真错淹掉）。**不改退出码、不进 `errors`**。

0. **能用百科就用百科**：先用英文名/中文名去百科（百度百科 / 萌娘百科）拿**官方中/英名**，再进 pixiv —— 百科有词源/别名/势力/声优/登场版本等文本线索，比 agent"看图认人"可靠，搜索引擎的模糊匹配也比 pixiv 的精确匹配更容易命中。
   **百度百科正确用法（2026-11-12 实测，三步）**：
   ① 浏览器打开 `https://baike.baidu.com/item/<中文名>`（裸 HTTP 会 403，浏览器正常）；
   ② 若页面提示「本词条是一个多义词，请在下列义项中选择浏览」→ **先在义项列表里点「游戏《<作品名>》中的角色」那条**（消歧页上没有 `.basic-info`，别在它上面找）；
   ③ 进到单义项词条后读取信息框：`.basic-info, .basicInfo-block, [class*="basicInfo"]` 只回几百字（`中文名`/`外文名`/`别名`/`所属`/`实装`…），拿外文名去 pixiv 搜。
   实例：`蕾米埃尔·丹` → 外文名 `Remielle Dan` → pixiv `レミエール・ダン`；`维琳娜·艾嘉德` → `Velina Airgid` → `ヴェリナ・エガード`；`菲欧妮`（多义词）→ 义项「游戏《绝区零》中的角色」→ 词条 **`菲欧妮·蕾法爱菈`** → 外文名 `Phoenix Reffaella` → pixiv `フィオニー・レファエラ`。
   ⚠ **三个坑（都实测过）**：
   - **裸 HTTP 会 403，不代表不可访问**：`web_fetch`/`requests` 拿百度百科一律 `403 百度安全验证`，**浏览器正常**。别用裸 HTTP 的失败判"百科不可用"。
   - **词条名可能带错字/不是全名**：`菲欧妮·雷法埃拉` 是 404（正确中文名是 **蕾法爱菈**）；`菲欧妮` 本身是多义词页。
   - **多义词页没有信息框**：必须先进单义项，`.basic-info` 才命中。
   萌娘百科：`api.php?action=query&prop=extracts` 可读但**不稳定**（TLS 握手超时 / RemoteDisconnected），且角色页的中/英/日名在信息框、不在 extract 正文（`action=parse&prop=wikitext` 未授权）→ 只作补充，用浏览器渲染页或人看。查不到就直接进第 1 步，别卡在百科。
   好消息：**日文全名 tag 页的推荐行本身就是跨语种字典**（如 `アナスターシャ・フョードロヴナ・スネージナヤ` 页的 chips 同时有 `#Tsaritsa`/`#Anastasya`/`アナスターシャ`/`安娜丝塔夏`/`氷の女皇`），第 0 步与第 2 步互为补证。
1. **起点是英文名或中文名**（不是自己拼的片假名）——用英文/中文名搜 pixiv 标签页；⚠ **英文/罗马字词条同样要确认身份**：常见英文名可能指向别的作品（2026-11-12 实测 `Roxy` 2,011 帖全是万智牌代牌、`Claret` 222 帖是ウマ娘），所以第 1 步只是起手，必须接着走第 2/3 步确认人；
2. **先看整页确认人是对的**，再读页面顶部那行**彩色推荐标签**：它给出这个角色的其它语种写法（中文名 → 日文正名 / 英文名）；
   ⚠ **中文起点本身也可能有多种写法**：`安娜斯塔夏` 只有 7 帖、整页几乎全是恋活人物卡，正确写法是 `安娜丝塔夏` 167 帖（推荐行还给出英文 `Anastasya`）。**若标签页被无关内容（恋活卡/别的 IP）占满，先换中文写法或用推荐行的英文名再搜一次**，判定标准始终是"页面上的人对不对"；
3. 推荐行里**没有目标语种**时：在下方作品列表里找**日文标题**的那件点进去，从作品标签行拿正确日文写法；
4. **最后才核计数**：`tm.py tags probe … --samples 3`，计数只用于在"已确认是同一角色"的写法之间挑高频（配 `--task/--group` 落证据）。

**硬规则（2026-11-12，两次发布踩过）：人名 / 角色标签，未确认身份不许定名。** 计数证明不了"这个词条就是她"：

- `コロンビア` 1726 帖（国家 / VTuber / 东方，样例是哥伦比亚圣诞配图）vs 正确 `コロンビーナ` 6863 帖（原神）——**高计数的错词条**；
- `レミエル` 181 帖（样例是原创天使男 + `星の翼` 的同名角色 `レミエル(星の翼)`，也偶有 ZZZ 作品混用）vs 正确 `レミエール` 1867 帖——**低计数也可能是错词条、或正确词条被混用**。两条正好互补：计数不能证明身份。
- **泛用字/常见词型**也会踩：星铁流萤的正确日文是 `ホタル(スターレイル)` 16,840（或中文 `流萤` 10,194 / 英文 `Firefly` 11,475），而单字 `蛍` 64,379 帖的样例是**原神の蛍（Lumine）**、`ホタル` 24,313 帖的样例是假面骑士/电影——**常见词本身不是角色名**（`templates/tags.md` 里"荧=`蛍(原神)`"是同一陷阱的旧例）。
- **同名但不是同一角色**（名字/拼写都对、人不对）：原神冰之女皇的正确日文是 `アナスターシャ・フョードロヴナ・スネージナヤ` 715（短名 `アナスターシャ` 754），而 `アナスタシア` 12,351 帖全是アイマス/Fate 的同名角色；`アナスタシア(原神)` **0 帖**（拼法不存在）。这类最容易骗过"名字听起来没错"的判断。

**已核写法表（2026-11-12，按上述流程逐条核过）**：

| 中文 | 英文/罗马字（作品 chip） | pixiv 日文标签 |
|---|---|---|
| 爱芮 | `Aria` | `アリア(ゼンゼロ)` |
| 南宫羽 | `NangongYu` | `南宮羽`（**pixiv 是繁体「南宮」**，简体不算；该角色确实没有日文写法） |
| 蕾米埃尔 | `Remielle` | `レミエール`（全名 `レミエール・ダン` 1717 帖，与 1867 几乎并列，选哪个属口味） |
| 千夏 | `Sunna` | `千夏(ゼンゼロ)`（单独写 `千夏` 命中低） |
| 桑多涅 / 桑德罗内（两种中文写法都常见） | `Sandrone` | `サンドローネ`（`(原神)` 变体并存） |
| 流萤（星铁） | `Firefly` | `ホタル(スターレイル)`（中文备选 `流萤` 10,194；单字 `ホタル`/`蛍` 都混别的作品） |
| 克拉蕾塔（ZZZ） | —（单写 `Claret` 222 帖是ウマ娘，不能用） | `クラレッタ` 404 / `クラレッタ・フリンツ` 347 |
| 菲欧妮·蕾法爱菈（ZZZ；`菲欧妮` 是多义词页，选「游戏《绝区零》中的角色」义项） | `Phoenix Reffaella`（作品 chip 常见 `PhoenixReffaella`） | `フィオニー・レファエラ` 625（短名 `フィオニー` 729 更高且样例干净；`フェニックス` 7,392 是メギド72/仮面ライダー，`Phoenix` 2,474 泛用） |
| 安娜丝塔夏（原神·冰之女皇） | `Anastasya` / `Tsaritsa` | `アナスターシャ・フョードロヴナ・スネージナヤ` 715（短名 `アナスターシャ` 754；`アナスタシア` 12,351 是アイマス/Fate；中文注意是「安娜丝塔夏」167 帖，`安娜斯塔夏` 只有 7 帖且全是恋活卡） |
| 维琳娜·艾嘉德（ZZZ） | `Velina Airgid`（chip `VelinaAirgid` 96） | `ヴェリナ・エガード` 487（百科外文名与 pixiv chip 互相对得上） |
| 哥伦比亚 | `Columbina` | `コロンビーナ` |

- `tags probe` 的失败行打 `n/a` 并排除在 `suggest` 之外（异常只到 stderr）；带 `--samples` 时每条样例两行（标题 / 共现标签）。
- **计数口径**：本工具取 `ajax/search/artworks/<tag>?s_mode=s_tag` 的 `illustManga.total`；tag 页 HTML 里的「illustrations」是**另一种口径**（2026-11-12 实测差 2.4 倍：`レミエール` 785 vs 1867）。同一期比相对高低即可，**别跨口径比绝对值**。
- **留证据**：`python tm.py tags probe "…" --samples 3 --task <期> --group g1` → 写 `publish/g1/tags_evidence.json`（`created_at`/`words`/每个标签 `count`+`samples`+`count_method`），`job write --names/--ips` 之前跑一次，出事能追溯；该文件已在清理白名单里。
- **体检清单**：`tm.py tags audit [--status published|all] [--strict] [--lint]` 列出每个组的标签与"有没有 `tags_evidence.json`"（只报证据有无，**不判断对错**）；`--strict` 有缺证据则退出码 1，可挂发布前检查；`--lint` 另报纯机械问题（>9 格 / 同物变体并列 / 英文带空格 / 工具平台词 / 简繁异体如 `宵宮`/`宵宫`），已发布组的每条会标「只能手改 pixiv」——和待发期"改 job.json"不是一个成本量级，排期时别混。已发老期按需逐个复核——推荐行直接给出的正名（如菲欧妮 → `フィオニー・レファエラ`）当年未必用对。

---

## 4. 发布桥（投稿自动化）

- 脚本：`pipeline\pixiv_upload_bridge.py --job <job.json> --port 8790`
  ＋ 油猴脚本 `pipeline\pixiv_uploader.user.js`（从 `GET /userscript` 装）。
- **端口 8790 是写死在用户脚本里的**，不要改。
- 流程：agent 起桥（**后台作业**）→ 人在投稿页点**油猴角标**（脚本刻意不自动轮询）→ 脚本从桥拉 `job.json` 与图片字节、自己组装 `File` 交给 pixiv → 人核对后点**「投稿」** → 人报 URL → agent **停桥**、回填 `status.json`。
- **安全边界**：桥只监听 `127.0.0.1`，但它在跑的时候，生效页面能读到 `/job` 和它点名的文件 ⇒ **任务做完必须停，不许常驻**。
- **⚠ 桥的路径约束（实测）**：`_safe_path()` 先 `os.path.basename()`，只在 `job.json 同目录` 与 `它的 upload/` 里找图。
  **本工作区的补丁**：`job.json` 增加 `imgDir`（相对本组目录），桥按它解析后再 basename 文件名。补丁上线前，图必须与 job.json 同单元。

---

## 5. 多组投稿

- **期 ≠ 投稿**。一期下 0..N 个组，每组一套 `job.json` ＋ `description.txt` ＋ 它自己的图。
- **组之间不共享图片文件**（复制/硬链接可以，引用不行）—— 否则改一处影响两期。
- `status.json.groups[]` 是**唯一**的"哪张图属于哪一期"的出处。
  **禁止**再把组信息写进别的 `job.json` 的 `note` 字符串里（本期就因此错过一次）。
- 历史形态：期根 `job.json`（＝单组）或 `post/`、`post2/`、`p1_*` 子目录（＝多组）。**新期统一 `uploads_job/g{n}/`**。

---

## 6. 文案（`description.txt`）

- **日中双语**，中文在上、日文在下（历史各期一致）。**可以为 0 字节**（用户明确要求过）。
- 角色名用日文正名；不写自己没把握的身份/设定（写错比留白更糟）。
- 模板见 `templates\caption_template.md`。

---

## 7. 闸门（**agent 读图的前置**，不是发布的前置）

**用户口径（2026-10-06）**：「投稿时不需要审核，因为发布的肯定是我看过的图。」
⇒ **发布流程里没有闸门这一环**；闸门只约束 **agent 自己看不看**。

**为什么要约束 agent 看图**：agent 用视觉工具读图 = 把这张图**上传到模型服务商**。画面命中敏感元素时，
账号有风险（用户 2026-09-24 明确要求）。所以"看不看"是**受控动作**，不是顺手动作。

- 本地 WD14：`comfyui-image-generation\scripts\wd14_gate.py <图…>`（可一次多张，只加载一次模型）。
- **BLOCK ⇒ agent 不看、不展示、不进上下文**（注意：`rating=questionable` 在本项目**不是** BLOCK，关键点标签才是）。
  BLOCK 的图 agent 只能做确定性变换（放大、按 mask 回贴），并应在 `job.json` 的 `note` 或 `status.json` 里
  记明"agent 未目视"——**这是给以后的人交代"谁看过什么"，不是发布检查项**。
- REVIEW 可看；OK 随意。

**发布前的检查项只有三条**（`publish.py check` 自动跑）：`submit=false`、图能解析、标签 ≤9。
`submit` 恒为 false —— **最后那一下「投稿」永远由人点**，那一下就是人工审核。

> **2026-10-12 用户定：机侧不再单独跑发布前检查。** 原话「以后不用做发布检查，因为发布的稿件都是我检查过的」。
> 流程简化为：**起桥**（`publish.py start <job.json>`，它内部仍会跑同一套预检，所以底线没丢）→ 人在投稿页核对并点
> 「投稿」→ 把作品 URL 报给 agent → **回填**（`publish.py record <task_dir> <group> <URL>`）→ 停桥。
> 上面三条仍是桥会替你挡的底线，只是不需要 agent 额外跑一遍 `check`。

---

## 8. 尺寸与放大

- 交付：**宽 2000**，高取偶（例：2000×1254 / 2000×1368 / 2000×2924 / 2000×3008）。
- 配方：**`4x-AnimeSharp` → Lanczos 到目标宽**（禁用原生 2x 模型，实测更软）。
- **一切进采样的尺寸（生成分辨率、mask 尺寸）必须是 8 的倍数**，否则 mask 与回贴会错位。
- 记录放大前后的清晰度（|Laplacian| mean/P99）作为客观依据。

---

## 9. 角色档案（防幻觉的核心）

写进 `status.json.characters[]` **和** README 的「已确认事实」一节：

| 字段 | 例（奥黛塔） |
|---|---|
| `name` | 奥黛塔 |
| `jp_tag` | `オデット` |
| `lora` | `character/odette_anima_v1.safetensors` |
| `trigger` | `odettegenshin` |
| `canon` | 齐颌短发；脑后蓝缎带结；左侧白蓝羽翼状大发饰；紫瞳；蓝色抹胸芭蕾裙；白裤袜 |
| `evidence` | `models/loras/character/odette_anima_v1.mp4` 抽帧 → `preview/lora_odette_frame0.png` |
| `prompt_do` | `odettegenshin`、`strapless blue ballet dress`、`white pantyhose`、`hair ornament` |
| `prompt_dont` | `long hair`；**负向里不许写 `short hair`/`bob cut`**（那是在对抗正典） |

**规矩**：`canon` 必须带 `evidence`；没有证据的进 `known_gaps`，**不许当事实用**。
（本期两次翻车都是"拿记忆当证据"：把角色的短发判成"退化"、把画面里的角色判成"无法确认"。）

---

## 10. 发布生命周期

```text
staged ──起桥──▶ publishing ──人点「投稿」──▶ published
   │                                            │
   └────────── 放弃/重做 ──▶ aborted            └─ 回填 artwork_ids / urls / published_at
```

- 起桥前：`job.json` 的 `files[]` 与磁盘逐一核对、每张再过一遍闸门、标签数 ≤9。
- 发布后**立刻停桥**，用 `publish.py record` 回填 `status.json.groups[]`，并把该组移出待发布清单。
- **机侧不做线上核对**（用户 2026-10-13 定）：投稿作品由**用户本人**检查过、拿到作品 id 才回报，
  **返回 id ＝ 没有要反馈的问题**。用户自己在上传前后改的标签/说明是他的自主调整 ——
  **不往 `job.json` 同步、不当作脚本错误排查**，机侧只记"已投出"这一个事实。

---

## 11. 清理

- **只对已发布的期做清理**；未发布期一律不动。
- **永不清理**：`status.json`、`README.md`、`decisions.jsonl`、canonical 资产、`uploads_img/ uploads_wf/ uploads_job/`、`references/ evidence/`、`keep[]` 点名。
- **默认回收**：`.runtime/**`、未被 canonical 引用的 working、桥日志（`bridge.log`/`bridge.err.log`/`job.json.log`）、`__pycache__`、一次性脚本。
- **本工作区实测的垃圾大头**（2026-10-06 量）：`task/` 下 **252 个一次性 `.py`**（`tail_utility` 52 个）；
  26 个期残留桥日志。**脚本进 skill，期里只留 recipe 与记录。**（252 个脚本 ＋ 34 个日志已于当日清除。）
- **工具**：`pipeline\tidy_published.py`
  · `--audit`（清理前必跑：待删归类 ＋ 危险类别命中 ＋ **可还原性**）
  · `--dry-run` / `--apply`
  · **默认移进 `<期>/.runtime/trash/<时间戳>_tidy/`（可反悔）**，`--hard` 才真删
  · **`.runtime/` 一律不参与清理**（工作台 ≠ 项目空间；清空 trash 是另一个显式动作）
  · 记账写 `cleanup_log_<日期>.txt`（逐文件）
- **2026-10-06 实做**：24 个已发布期，**1039.1 MB / 788 个文件移进 trash**（保留 711.2 MB）；
  危险类别 0 命中；24/24 期交付图 172 张全留。

---

## 12. 存储现状（2026-10-06 实测，用来校准"要不要担心磁盘"）

| 指标 | 数值 |
|---|---|
| 全库 32 期 | **3339 MB / 4295 个文件** |
| 中位数 | **37.8 MB / 期** |
| 最重 | `tail_utility` 571 MB / 752 文件 |

⇒ **磁盘不是主要矛盾（全库才 3.3 GB），文件数与脚本数才是**。
不要为磁盘做过度设计（不设 `budget_mb` 硬阈值）；优先指标是**文件数、一次性脚本数**。

---

## 13. 环境事实与硬边界

| 项 | 值 |
|---|---|
| ComfyUI | `http://127.0.0.1:7187`，启动 `G:\ComfyUI_new\comfyUI.bat`；**多会话共享**，会被别的会话 `/interrupt` ⇒ 一次只渲一张、被打断要重投 |
| Python | `E:\conda\envs\sdenv\python.exe`（`-X utf8`） |
| 发布桥 | `127.0.0.1:8790`，投完即停 |
| **绝不触碰** | `G:\ComfyUI_new\output\`（混合目录，曾误删用户 17 个文件）；`input\`、`models\`、ComfyUI 树、桌面/下载 |
| 干活范围 | **只在 `G:\ComfyUI_new\agent_work\` 内**；动范围外的东西要用户逐文件点名 |
| 网络 | 只有 Python＋本地代理 `127.0.0.1:6132` 这条路（`pipeline\fetch_url.py`） |

---

## 14. 迁移（历史期 → 标准）— **2026-10-06 已执行**

用户口径：**未发布的必改；已发布的只保证 `status.json` 检索得动**（目录不改，靠 `dirs` 指到实际名字）。

### 14.1 已发布期（24 组）— 不动目录

`dirs` 已经逐期指向实际目录：`img: "upload"`、`art: "candidates"`、`ps: "ps_edit"`……
**这就是"约定俗成也要专门开一项"的作用** —— 目录足够灵活，而自动化始终只读 `dirs`，不猜路径。
脚本一律通过 `status_lib.resolve_for_job()` / `dirs` 取值，不要硬编码 `upload/`。

### 14.2 未发布期（7 期 / 8 组）— 已按标准迁移

`pipeline\migrate_tasks.py`（有 `--dry-run`）：

| 动作 | 从 → 到 |
|---|---|
| 交付图 | `upload/` → `uploads_img/` |
| 图稿库 | `candidates/` → `art/` |
| 人改稿 | `ps_edit/` → `ps/`（已存在则合并） |
| 参考 | `refs/` → `references/` |
| 投稿单元 | 期根 `job.json`+`description.txt` → `uploads_job/g1/`；子目录单元（`post2/`）→ `uploads_job/g{n}/`，其 `upload/` 并入期 `uploads_img/` |
| 新建 | `uploads_wf/`、`evidence/`、`.runtime/{scratch,cache,logs,trash}` |
| 每个 job.json | 写 `imgDir = "../../uploads_img"` |
| 文本 | README.md / status.json 里的旧目录名替换为新名 |
| 收尾 | 重扫 `status.json`（dirs/keep/groups）落盘 |

迁移后 `check_status` = **0 问题**；两个组都用 `publish.py check` 复验过（`imgDir` 解析到图 ✓）。

### 14.3 `wf/` 为什么保留原名

`wf/` 是**工作流仓库**（含试错），历史 tooling 与 README 都按这个名字引用；
`uploads_wf/` 的定义是"**与交付图对应的最终可复现 workflow**"，所以它在新期里**先建空目录**，
定稿时把最终那份复制进去 —— 两者不是同一个东西，不合并。

### 14.4 未做的

- 已发布期的目录**一律不搬**（README 与会话记录都按旧路径引用，搬了会断链）。
- 期名仍三种格式并存（`tail_utility` / `vesna_tied0930` / `theme20260913`）；旧的**不改名**。

---

## 15. 操作目录（常用操作的唯一实现）

**规则：同一个操作只有一个实现。** 出现第二个功能相似的脚本 = 项目负债；
**能在这台 ComfyUI 里用原生节点做完的，就不要在 Python 里再写一遍。**
判断顺序：引擎原生 → skill 已有脚本 → 只改参数（写进 recipe）→ 才轮到新脚本（且须作为 canonical artifact 登记）。

### 15.1 已核实的原生节点（2026-10-06 查 `/object_info`）

| 用途 | 用这个 | 本机 |
|---|---|---|
| **按 mask 把重绘结果贴回原图** | **`ImageCompositeMasked`**（`destination`＝原图、`source`＝解码结果、`mask`） | ✓ |
| mask 羽化 | **`FeatherMask`** | ✓ |
| mask 外扩/收 | `GrowMask` | ✓ |
| mask 布尔运算 | `MaskComposite`、`InvertMask`、`SolidMask`、`CropMask` | ✓ |
| 图→mask | `ImageToMask(channel=red)`、`LoadImageMask`、`MaskToImage` | ✓ |
| 区域提示词 | `ConditioningSetMask`、`ConditioningSetArea`、`ConditioningCombine` | ✓ |
| 局部重绘去噪 | `SetLatentNoiseMask` | ✓ |
| 放大 | `ImageUpscaleWithModel`、`ImageScale`／`ImageScaleBy` | ✓ |
| 拼接/裁切 | `ImageStitch`、`ImageCrop` | ✓ |
| ❌ **本机没有** | `MaskBlur`、`MaskFromColor` | ✗ |

### 15.2 规范实现：局部重绘（**全在 wf 里完成，不出 Python**）

```text
LoadImage(init) ─VAEEncode─┐
LoadImage(mask) ─ImageToMask(channel=red) ─GrowMask ─FeatherMask ─┬─► SetLatentNoiseMask ─► KSampler(denoise 0.4~0.6)
                                                                   │                              │
                                                                   │                        VAEDecode
                                                                   │                              │
                                                                   └──────────► ImageCompositeMasked(destination=init, source=解码结果, mask=同一个)
                                                                                                  │
                                                                                            SaveImage
```

**为什么必须用 `ImageCompositeMasked`**：`SetLatentNoiseMask` 在 Anima 上不是"只动 mask 内"
（VAE 往返会让 mask 外也变一点），所以历史上我们在 Python 里写 `merge_back.py` 做贴回。
那件事**本来就是 `ImageCompositeMasked` 干的** ⇒ 直接用原生节点，少一个脚本、少一处口径漂移。

**仍需 Python 的两件**（本机确实没有对应原生节点，且属于"确定性变换"）：
① 从画布的彩色图层推 mask（`layer_L1/L2` → 二值 mask ＋ 去碎块＋补洞）；
② 数值验收（对照图、清晰度、两图差值的分区统计）。

### 15.3 交付配方（唯一实现）

| 操作 | 实现 |
|---|---|
| 放大到交付尺寸 | skill 的 `chain_upscale` / `resharp_batch`（4x-AnimeSharp → Lanczos → 8 倍数兜底） |
| 闸门 | `wd14_gate.py`（可一次多张，只加载一次模型） |
| 标签池实测 | `probe_tag_count.py` |
| 投稿 | `pixiv_upload_bridge.py` ＋ 油猴脚本（投完即停） |
| 待发布清单 / 校验 | `list_staged.py` / `check_tasks.py`（**待改成读 `status.json.groups[]`**） |

### 15.4 现状（2026-10-06 实测，就是要修的东西）

`task/` 下 **252 个一次性 `.py`**：`tail_utility` 52、`lumine_hospital_20261004` 38、`duo_bedroom_bondage_20260930` 30、
`vivian_Phaethon1001` 28、`wall_arrest20260925` 27……它们**几乎全是上面几张表里那几件事的变体**。
规范化后：通用逻辑进 skill 的 `scripts/`，每任务只留 **recipe（wf JSON）＋ 记录**。

---

### 15.5 已落地的新工具（2026-10-06）

| 工具 | 干什么 |
|---|---|
| `pipeline\status_lib.py` | 元数据读写**唯一实现**；`resolve_for_job()` 与桥 `_safe_path()` **同一口径**（含 `imgDir`、越界保护） |
| `pipeline\check_status.py` | 对账（`--json`）／升级 v3（`--upgrade`，备份 `.bak`）／`--dry-run` |
| `pipeline\list_staged.py` | 待发布清单，**只读 `status.json.groups[]`**（老版本靠猜，误报过 `lumine_hospital_20261004`） |
| `pipeline\publish.py` | `check`（预检：submit=false／图可解析／标签 ≤ budget−1／note 有闸门结论）、`start`（起桥）、`record`（回填 id/urls/log） |
| `pipeline\new_task.py` / `add_group.py` | 建期骨架／加投稿组（自动分配 `g{n}`、写 `imgDir`、登记进 status） |
| `pipeline\bridge_selftest.py` | 桥的自我测试（只走本机 HTTP，不投稿；改过桥必跑） |

**2026-10-06 已执行**：252 个一次性脚本 ＋ 34 个日志 ＋ 2 个 `__pycache__` 全部清除
（清单 `cleanup_log_20261006.md`）；31 个期的 `status.json` 升级到 v3（29 个 `.bak` 备份）。

---

## 16. 已知坑

30+ 条实测坑（标签框提交键是空格、`原创`与`AI=是`矛盾、窄条 mask 不适合重绘、`LoadImage` 的 MASK 是 `1−alpha`、
负向一长就失效、采样分辨率会翻转失败模式、GPU 三条硬规矩、油猴角标会盖住「投稿」按钮……）
**不在这份里重复**，全部在 `README.md` 的「坑」一节 —— 那是唯一出处。

---

## 17. 待讨论

1. ~~`imgDir` 补丁何时上~~ → **2026-10-06 已上并验证**（`bridge_selftest.py`：字节 sha256 一致、越界 `imgDir` 被 404 拒）。
2. ~~B 档迁移（把未发布期的 `upload/` 迁到 `uploads_img/`）是否值得做~~ → **2026-10-13 作废**：
   已无"未发布的旧布局期"（`list_staged.py`：待发布 0、制作中 5 组全是新建的 v3 期、设计 1 个无 job.json），
   剩下的旧布局期都是**已发布**的，按 §1 的迁移原则不动。
3. `decisions.jsonl` 现在一个期都没有；**是否从本期开始强制记**（会立刻增加写入量）。
4. 期名格式：历史期有 `tail_utility`（无日期）、`vespa_tied0930`（日期在尾）、`theme20260913`（前缀+日期）三种；
   标准是 `{name}_{YYYYMMDD}`。**已发布的不改名**（会断链），新期照新规 —— 是否要给旧期加一个 `aliases[]` 字段？
