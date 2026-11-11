# 提示词写法速查（任务无关）

> **权威版在 skill**：`C:\Users\Administrator\.dsh\skills\comfyui-image-generation\references\prompt_writing.md`
> （`SKILL.md` 有摘要一节「Writing the prompt — structure, negation, costume swaps」）
> **速查表（可抄的前缀/负面/骨架模板 + 词表 + if→then + 参数）**：
> `C:\Users\Administrator\.dsh\skills\comfyui-image-generation\references\prompt_cheatsheet.md`
> 本文件是出图时不用切文档的速查，规则以 skill 为准。

## 硬性要求：一级用空行，二级用换行

**区块之间空一行（`\n\n`），区块内部一个要素一行（单 `\n`）。** 实测语料（536 条实际出图提示词，
2026-09-28 采集）：85% 在区块内部用单换行，中位 9 行 / 4 个空行区块。所以粒度是**行**——
姿势一行、缚法一行、表情一行、服装一行；只有 4% 是一条到底。

经验顺序（类别平均相对位置，0=首 1=尾）：

```
风格/质量块（固定词块，57% 的语料逐字相同）
0.06–0.17
场景 / 镜头（视角、取景、背景）            0.35–0.45
主体 + 姿势 + 缚法 + 表情                  0.49–0.61
角色身份 + 外观 + 服装                     0.71–0.75   ← 角色块放最后 1/3（换人只改一块）
```

`[plugin]` 的"质量 → 主体 → 服装 → …"是另一种排布，同样可用；**同一系列内保持一致**即可。
角色身份块位置实测：284 条带 `名字 \(系列\)` 的提示词平均位置 0.71，69% 在后 1/3。

JSON 工作流里写 `\n\n`；ComfyUI 界面里就是空行。理由：提示词是给人**手动改**的，人的注意力
有限，黏成一坨的长文本没法定位关键要素。2026-09-21 交付的一版把六组压成一行，用户当场要求
返工（"人的注意力是有限的，处理不了那么多黏着的滔滔不绝的文本"）。

> 语料分析（词频、负面模板、身份块位置、权重幅度、绳索词表）：
> `experiments/prompt_organize/analysis/{corpus_stats,extra_stats}.md` +
> `sample_prompts.txt`（精读样本）；复现脚本同目录 `analyze_corpus.py` / `analyze_extra.py`。
> **语料只证"惯例"，不证"有效"**——因果仍以本文件与 skill 里的实测量为准。

**负向词越多，每个词越弱。** 同日实测（同一 LoRA、同一种子）：60+ 词的长负向（鞋类还加了
`(shoes:1.45)`）压不掉一双鞋，反而因负向过载把整张图渲染成绿/红海报化；换成 20 词短负向
（鞋只留 `shoes, high heel`）+ `cfg 8 / 20 步`，鞋直接消失。**先减词，再调权重。**
语料里负向还承担"第二块画布"：材质/风格纠正 55%、服装残留清除 14%、裸露压制 11%、
多人压制 10%、姿势/器具压制 6%（`hanging rope, suspension, ribbon, satin ribbon`）。

## 六条硬规则

1. **正向里绝不写否定句。** `no apron` 会被读成 *apron*；`nothing at all in the middle` 会被读成 *middle*。
   写肯定式，把不要的东西放进**负面**提示词。定量约束（"只露一条边"）同样写不进正向。
2. **换装：目标服装写进正向、原服装写进负面，并从角色块里删掉原服装。**
   原服装的**配套标记**（头饰 / 鞋 / 围裙 / 长袖）必须一起处理，否则画面会被拉回原样。
   实测：白裙从 0/4 变成 4/4。不要写 `instead of` 条件句，也不要 `no apron` 这类正向否定句。
3. **动作短句 > 几何描述。** `pull down the dress on crotch with both hand` 一次命中；
   "中间压平成平面、外角高于髋线、只露窄窄一条"被忽略 8 张。要精确几何就上 ControlNet / 遮罩。
4. **写主题词前先查它到底指什么**（日文网络/服装/梗类词查 pixiv 百科、萌娘百科）。查错的代价是整批报废。
   2026-09-16 把 `かぼちゃパンツ`（灯笼裤）画成"南瓜道具"，12 张全废。
5. **借词只借 danbooru 原生概念 tag，不借别人 LoRA 的私有触发词。**（2026-09-17 实测，见 §借词）
6. **姿势词描述的是身体形态，与重力方向无关。**（2026-09-17 实测，见 §姿势与重力）

## 结构

```
masterpiece, best quality, 1girl, solo, <角色触发词 + 固定外观短语>,

<场景句：她在哪、发生了什么、在做什么动作、什么表情>。
<可选：环境如何呼应>

<着装短语>, <动作短语>, <表情短语>,
<环境物件短语>,
<画风/技术短语>

NEG: <被替换掉的原有服装/设定>, <要避免的缺陷>, low quality, worst quality, ...
```

- **Anima（qwen-image）：** 场景/氛围/事件用**句子**，组成元素用**逗号短语**。
  记法：**"发生什么"用句子，"有什么"用短语。**
- **Illustrious（SDXL）：** 全部用 tag 短语（含场景）。
- 顺序：quality → subject → body → clothing → expression → pose → environment → composition
- 开头质量词；重要特征给 2–4 个同义短语；负面 1–2 行。

## 多主体（两个角色同框）：`;` 分块 + 屏幕位置绑定（2026-09-19 实测，权威版在 skill §3）

单主体的写法（上一节）不足以撑起两个角色。不做结构化会同时出三个问题：
**两人身体糊成一团、谁是哪个角色会在种子之间翻转、故事依赖的高低/姿势关系丢失。**

```
<场景>：在哪、天气、地面
;
<全局动作>：一句话说清两人的关系
;
left <角色名>: <触发词+特征 tag>，<这个角色自己的姿势与状态>，
;
right <角色名>: <触发词+特征 tag>，<这个角色自己的姿势与状态>，
;
<质量尾>
```

每一块都是承重的，缺哪块坏哪块：

| 元素 | 缺了会怎样 |
|---|---|
| `;` 分块 | 类别互相渗透，姿势词挂到错误的角色身上 |
| `left <名>` / `right <名>` | **角色身份在种子之间翻转**——这是单条最有效的修复 |
| 全局动作句 **和** 各自的动作 | 交互描述不足，两人会做同一件事 |
| 被动方的**状态词**（`shy` / `looking down` / `blush`） | 情绪完全读不出来 |
| **带风格**的质量尾（`painterly style, soft gradient shading, dramatic lighting, volumetric light, trending on ArtStation`） | 输出像扁平的 3D 游戏渲染。**`masterpiece, best quality, absurdres` 不构成风格** |

**对照证据**：同一 `waiANIMA_v10Base10` + `qwen_3_06b_base` + `qwen_image_vae`、
`euler/simple/30步/cfg8/832×1216`、**两边都没用 LoRA**，
唯一差别是提示词文本：

- 用上述分块写法 → 一个蹲下伸手去够另一个的鞋，另一个站着、脸红、低头、**红绳反缚双臂**；
  身份正确、高低关系正确、动作读得出来
- 用 tag 堆 + 一句场景叙述（同参数、4 个种子）→ **四个种子同一种失败**：两人都蹲在地上、
  束缚变成胸前斜挎的绶带、两人服装没有分开、谁是哪个角色随种子变化

采样参数完全相同，所以**结构就是全部原因**。

**参考提示词还示范了"不要做什么"**：不跟角色的既定服装用负面硬顶、不写 `1girl, solo`、
负面只留缺陷词。

## 不要提示"细小且罕见"的细节 —— 留给重绘（2026-09-19）

一个细节值得写进提示词，要**同时**满足两条：

1. **训练数据里常见** —— 罕见的物件没有先验，写了也是废词
2. **在画面里足够大** —— 太小的话就算画对读者也看不见；而且分辨率越高镜头越远，反而更小

**两条都不满足的，不要写进提示词。**典型例子：**把两根鞋带打成一个结**。

代价有三层，第三层最坑：

1. 模型画不好
2. 算力从主体上被挪走
3. **它会"偷走"材质**——一旦提示词声明了"脚被绑住"，束缚材质就落到脚上，
   **本该绑在手臂的那条就没了**（见实验 t5：束缚词换四个位置，全都落在脚踝）

正确做法：**放到重绘阶段处理，而且在目标的裁剪块上做**，不是整张加大
（项目既有：想让某个小主体更精细，**裁到它再放大**）。

所以 P5 的写法是：脚只写 `feet held together` 这个**姿势**，
鞋写 `white socks, white sneakers`，**鞋带结留到重绘**。

## 四条通用规则（2026-09-19 实测 + 用户评审建立）

### 1. 朝向必须写进提示词，骨架控制带不过去

`view from behind` / `view from front` / `side view` 是**唯一可靠的朝向锚点**。

**OpenPose 骨架无法指定前后**——正/背面在二维投影上关节点几乎重合，透视形变太小，
模型不会把它当朝向用。**实测**：用侧后方相机渲染的骨架喂进去，出图**仍然是正面**。

### 2. 不要给镜头外的肢体命名 —— 被遮挡的同样不能写

**模型会为了"画出你点名的部位"而强行修改姿势。**
**实测**：写了 `arms bondaged behind her back`（隐含"手"）时，本来正确的**直臂缚**
被改成**双臂叠成 W 形**——就是为了把手露出来。

⇒ **手出框时只写 `arms behind back`**，不要写 hands / wrists。

**遮挡物与取景框等价**（2026-09-19 补）：人在 Photoshop 里涂了灌木盖住手臂之后，
提示词**必须删掉手臂的从句**，而**仍然可见的胸前绳要保留**。
即：**只描述画面里剩下能看见的东西**，被遮住的一律不提。

验证（该过程图整理时已删除）：`task/theme20260919/candidates/_sheet_t13.png`——删掉手臂从句后，
人涂的遮挡被完整保留、叶子被接回 AI 质感，绑法没有被扭改。

### 3. 胸绳是正常的，**绑法一致性**才是要求

五花大绑／日式平行臂／直臂缚**都不止拘束双手，还要把臂约束在躯干上**，
所以**胸前有绳是这类绑法的正常构成**，不要当缺陷去修。

真正要盯的是**全篇绑法一致**：把绑法措辞固定成一个常量、每格**逐字复用**，不要每格重写。
实例：`red rope, arms behind back, red rope wrapped around her arms and chest,`

### 4. 「不要提示细小罕见细节」的例外

那条有个例外：**当画面里没有会造成歧义的其他元素时，可以写。**
实例：足部特写、**画面里没有绳**，此时写"一只鞋的鞋带松了拖在地上"是安全的——
不会被材质归属问题干扰（对比同一格里既有"脚被绑"又有"臂被缚"时，材质会被抢走）。

## 起手模板

- `workflow_anima_lora.json`（Anima + 角色 LoRA，整图出图）
- `workflow_illustrious.json`（Illustrious tag 式）
- `workflow_anima_inpaint.json`（掩膜局部重绘；mask 外基本不动）
- `workflow_upscale_4x.json`（放大，默认 4x-AnimeSharp）

整图模板有两处占位符：`EXPLAIN_THE_SCENE_IN_A_SENTENCE_HERE`、`ELEMENT_PHRASES_COMMA_SEPARATED`。

## 借词：只借"原生 tag"，不借"私有触发词"（2026-09-17 实测）

本地 `models\loras\bdsm\` 有整套束缚类 LoRA，每个的 civitai 元数据里都带 `trainedWords`
（全集摘录在 `data/lora_trigger_words.txt`）。**照抄这些词之前必须分清两类**：

| 词的类型 | 能否脱离那个 LoRA 生效 | 例 |
|---|---|---|
| **danbooru 原生概念 tag** | ✅ 能 | `bound` `bound arms` `bound legs` `bound wrists` `bound ankles` `restrained` `suspension` `midair` `cocoon` `on stomach` `arched back` `bent knees` `bent elbows` |
| **该 LoRA 的私有触发词** | ❌ **不能，脱离就是废词** | `ebitie` `crossedlegtie` `neck to ankle tie` `CHShibari concept` `CircleTie` `spdrwrp` `WHDB concept` `5ringstie` |

实测对照（同一套提示词、同一底模）：

- 用 danbooru 原生词 → `suspension, midair` 真的把角色吊起来了，`bound legs` 真的把腿缠满了
- 用私有触发词 → `ebitie` / `neck to ankle tie` / `bent knees, bent elbows` **完全没反应**，姿势一个字没变

**方法论**：想借某个 LoRA 的写法，先看它的 `trainedWords` 里哪些是 danbooru 上真有的 tag，只搬那一部分。

### 材质无关的束缚词表（本项目最有用的一条）

想要"被绑住"但**不要绳子**时，用这套 —— 它们只表达"被束缚"，不指定材质，
材质交给正向里的 `red ribbon` / `red satin sash` 决定：

```
bound, bound arms, bound legs, bound wrists, bound ankles, restrained
```

**不要再往正向堆材质形容词**（`taut`、`tightly wrapped`、更宽更亮……）。缺先验的东西堆形容词堆不出来，
这是 2026-09-16 "几何描述被忽略 8 张"的同一个失败模式。**换语义，不要加副词。**

来源：`Spider Wrapped` LoRA 的官方说明原话 —— 它 "also works as a **rope replacement** by using the
standard tags `bound, bound arms, bound legs, bound wrists, bound ankles`"。

## 查一件"不知道叫什么"的服装（2026-09-17 建立）

要给一件不认识的服装写提示词，**先查 danbooru 的 tag 体系，别硬猜**。
safebooru 的公开 API 曾在本机可用（danbooru 主域被解析屏蔽）：

> ⚠️ **2026-09-20 复测：这条路当前是断的。** `safebooru.donmai.us` 无论走不走代理都返回
> **403 Forbidden**，`gelbooru` 的 dapi 返回 **401 Unauthorized**（已要求 API key）。
> 所以"查规范 tag"这一步目前只能靠：① 本地 `data/lora_trigger_words.txt`；
> ② 已装 LoRA 的 `trainedWords`；③ 经验判断 —— 并且**必须把"未验证"标出来**，
> 不要把自己猜的词说成 danbooru 原生 tag。要恢复这条通路，得先找到可用端点（重新跑 `probe_booru.py`）。

```bash
# 1. 按名字片段找规范 tag（是否存在、有多少帖）
https://safebooru.donmai.us/tags.json?search[name_matches]=*dudou*&search[limit]=20

# 2. 取该 tag 的实际帖子，读 tag_string —— 里面就是这件衣服的**组成 tag**
https://safebooru.donmai.us/posts.json?tags=dudou+order:score&limit=3
```

**为什么必须查**（2026-09-17 实例）：

- 想用 `asymmetrical clothing` 描述"斜襟" → 查了才知道**这个词根本不存在**
  （只有 `asymmetrical_panties` / `asymmetrical_bra` 这类零散词）。差一步就写了个废词。
- 想用 `single shoulder` → 规范名其实是 **`single_bare_shoulder`**（36 099 帖）。
- 判断"某件衣服是不是某个官方服装"同样靠组成 tag：
  `millennium_cheerleader_outfit_(blue_archive)` 是 danbooru 上最主流的啦啦队服，
  但它的组成是 **halterneck + detached collar + pleated skirt + sneakers** → 一眼排除（我们要的是短裤）。

**查不到规范名，就等于这件衣服没有规范名**，那就用组成 tag 描述，并遵守两条：

1. **结构词优先**：先写服装类别（`dudou` / `halter top` / `letterman sweater`），再写颜色、材质、纹样。
2. **"怎么穿在身上"的关系用句子写**（Anima）："斜襟""单侧敞露""只靠颈后细绳挂着"这类**关系**
   没有可靠 tag，靠负面约束也拿不到。实测有效的写法：

   > `the red embroidered panel is held only by a thin cord behind her neck, so it hangs loosely and
   > slants diagonally across her chest as she raises one arm, leaving one side of her body bare`

**"不贴身"怎么表达**：把紧身词压进负面 —— `tank top, sleeveless shirt, strapless, tight clothes, fitted clothes`。
实例：把 `halter top / crop top` 换成 **`dudou`** 后，画面从"紧身胸衣"变成"一片挂着的绣花布片"，
是那次迭代里最有效的**一次单词替换**。

## 姿势与重力无关（2026-09-17 实测）

**想要一个"空中的姿势"，不要去找吊缚专用词 —— 用已有的、有先验的地面姿势词，再单独声明在空中。**

```
lying on stomach, arms behind back, legs bent, arched back, suspension, midair
```

这套一次命中"悬浮 + 驷马式屈膝 + 手臂反缚"，而且**两个种子都成立**（`probe4a` / `probe4b`）。

原理：姿势词描述的是**身体形态**，`suspension, midair` 描述的是**在不在空中**。两者正交，可以自由组合。
之前绕远路去找"吊缚专用词"（`ebitie` 之类）是南辕北辙。

## 角色块与换装

### 角色 LoRA 的官方 trainedWords（照抄，别自己编）

`deepseek_whale_girl_maid_anima_lora_clean` 的 civitai 元数据把 prompt 明确分成两块，
**这个分块是官方的，也决定了哪些服装标记"甩不掉"**：

```
[Identity / 任意正面或三分之四视角]
deepseek_whale_girl, blue hair, very long hair, wavy hair, gradient blue hair, bangs, ahoge,
blue eyes, whale fin ears, blue hair bows, white frilled maid headdress

[Maid outfit / 正面全身]
deepseek_maid_outfit, navy blue maid dress, white frilled apron, blue whale emblem,
dark blue neck bow, blue gemstone brooch, puff sleeves, long sleeves, gold trim,
blue whale tail, starry tail pattern, frilled thighhighs, white thighhighs,
thighhigh bows, black mary janes, ankle strap shoes, low heels
```

**关键**：`blue hair bows` 和 `white frilled maid headdress` 在 **Identity 块**里 ——
它们是"角色身份"的一部分，所以换个提示词根本甩不掉，**必须在负面写官方原词**才压得住。
实测：负面加上 `blue hair bows, thighhighs bows` 后，袖口和腿上的蓝蝴蝶结全部消失。

### 换装版（白裙/黑底等场景实际用的）

```
deepseek_whale_girl, blue hair, very long hair, wavy hair, gradient blue hair, ahoge,
blue eyes, whale fin ears, blue whale tail, starry tail pattern,
white dress, plain white summer dress, short puff sleeves, white sundress,
white thighhighs, barefoot
```

- LoRA：`character\deepseek_whale_girl_maid_anima_lora_clean.safetensors`（model 0.8 / clip 0.75）

### 换装的三条硬规则（2026-09-16 实测，代价两轮重出）

1. **只否定主体服装不够**。把 `navy blue maid dress` 放进负面、却留着
   `white frilled maid headdress`，出来的白裙**仍然像女仆装**。
2. **角色块里的鞋会赢过正向的 `barefoot`**。沙滩场景必须把 `black mary janes` 从正向删掉、
   放进负面，否则出现"穿皮鞋踩沙"。
3. **目标服装直接写进正向；原服装只写进负面。**

### ⚠️ 角色特征 ≠ 待清理的残留（2026-09-17 更正）

耳侧那片**蓝色鳍 + 白色扇贝边**是她的 **`whale fin ears`（鳍耳）**，是 Identity 块里的角色设计。
2026-09-17 我连续两轮把它误判成"女仆头饰漏出来了"，还往负面加了 `(white frilled maid headdress:1.3)` ——
**那是在跟角色自己的特征较劲，白费算力。** 对照图：`task/theme20260917/preview/head_check.png`。（整理时已删除）

判据：**左右对称、长在耳朵位置、有明确的鳍形轮廓** → 是角色特征，别动。
不对称、像蕾丝花边浮在头发上 → 才可能是残留的服装标记。
**2026-09-20 又栽在同一类上**：沃雅妮莎人鱼形态的**大而圆的鱼眼**
（设定原型就是鱼）被我判成“被模型画成了人偶眼、比原版差”，还据此改了裁剪策略重跑一遍。
用户更正：“又大又圆是对的，因为其原型就是鱼，鱼眼就是这样的”。

⇒ 判据扩充：**先问“这是不是角色设定的一部分”，再问“这是不是缺陷”**。
尤其是当“缺陷”恰好能被角色的原型解释时（水生生物 → 大眼、鱾、鱼尾）——
那只能是特征。**不要在没问过的情况下把它写进负向去压。**


## 绳缚 / 束缚题材（本项目账号主方向）

- **不需要绳缚 LoRA。** 用上面那套"材质无关的束缚词" + 明确写出材质即可；
  挂第二个 LoRA 反而有干扰角色特征的风险。
- **换材质**：材质词写正向（`red ribbon wrapped around her whole body`），
  原材质词写负面（`rope, ropes, hemp rope, jute rope, rope bondage, shibari`）。
  和换装是同一套逻辑。
- "包裹感"可以借 `wrapped up tight, ribbon cocoon` —— 这是 `Cloth Mummification/Cocoon` LoRA 的
  **官方训练词**（比自造的 `wrapped up like a gift` 更准）。
- 吊缚悬浮：`suspension, midair` 一起写。

## 负面提示词怎么写

1. **被替换掉的服装/材质，用它们的官方原词**（见 §角色 LoRA 的官方 trainedWords）。
2. **不要的东西**：`floor, ground, shadow on ground, gradient background, background scenery`
   （纯黑底场景必备，否则模型会自作主张加地板/渐变）。
3. **缺陷词**：`low quality, worst quality, lowres, blurry, pixelated, jpeg artifacts, bad art,
   poorly drawn, bad anatomy, bad hands, extra finger, extra limbs, deformed, mutated, cropped,
   signature, watermark, text, logo, error` + 尺度相关（`nude, lingerie, see-through, child`）。
4. 负面控制在 **1–2 行**。

## 一个可量化的规律：蝴蝶结数量 ≈ `bow` 出现次数（2026-09-17 实测）

**图里长出几个蝴蝶结，基本等于提示词里 `bow` 出现了几次。**

- 写了 2 次（`big red ribbon bow in her hair` + `big red bow on her back`）→ 出来 **4 个结**
- 只写 1 次 → 出来 **1 个结**

推论：**想要唯一一个发饰，就只提一次 `bow`**，并把它和颜色、位置锁在同一个短语里
（`giant red ribbon bow at the nape of her neck`）。只写 `bow` 不锁位置，模型会在身上到处生结。

## 画布分辨率本身就是"取景"开关（2026-09-17 实测）

> **2026-09-21 补充：分辨率不只改取景，还改"细节的真伪"。**
> 配对种子、同一提示词、同姿势，只改画布（832×1216 vs 1232×1800，**同比例**）各 10 张，人眼数手指：
> **小尺度 0/20 只手多指、4/20 缺指；大尺度 5/14 多指、0/14 缺指**（多指 Fisher **p=0.007**）。
> 总异常率没有显著差别（20% vs 36%，p=0.44），**变的是失败模式的方向**：
> 小尺度把手指**合并**，大尺度**凭空补出**手指。⇒ **别直接在 1800 采样；按 ~1 MP 出图再放大。**
> 完整数据见 `scale_vs_fingers` 实验（目录已随标准化清理删除，数据留根 README 坑 17）。

**同一提示词、同一种子、比例固定 7:9，只改边长**：

| 分辨率 | 像素 | 耗时 | 取景 |
|---|---|---|---|
| 560×720 | 0.40 MP | 23 s | 近景半身，头占画面很大 |
| 896×1152 | 1.03 MP | 47 s | 半身 |
| 1232×1584 | 1.95 MP | 108 s | 到胯 |
| 1400×1800 | 2.52 MP | 156 s | 更远，看到大腿 |
| 1664×2432 | 4.05 MP | **326 s** | 镜头拉过头：天空被压成顶端一条窄带、海床整个掉出画面 |

**规律：分辨率越高，模型越倾向把镜头拉远。** 三人场景把效应放大：896×1152 时三人撑满画面，
1400×1800 时缩到画面中间，**多出来的像素几乎全给了天空和沙滩** —— 每个角色分到的像素只多约一成，
算力却花了 3 倍。

**4 MP 上还多出一个新症状：重复母题。**（2026-09-20 实测，`task/theme20260920/candidates/_probe_4mp.png`）（整理时已删除）
同一套提示词、同一种子，832×1216 出**一个**船锚，1664×2432 出**两个** —— 上面一个大锚，
下面又长出一个小的。多出来的空间没有被填成细节，而是被拿去**再画一遍同一个主体**。

**耗时是超线性的**：4× 像素 → **6.7× 时间**（1.01 MP ≈ 49 s → 4.05 MP ≈ 326 s，30 步）。
单步从 1.5 s/it 变成 10.3 s/it，因为权重已经在 offload 边界上反复搬运。
**显存倒是没问题**（峰值约 3.8 GB / 6 GB，无 OOM）—— 卡住的是时间，不是容量。

> **由此得到一条容易搞混的区分：放大 ≠ 高分辨率重出。**
> 放大（`ImageUpscaleWithModel`）**不改构图**，只是把已认可的画面变清晰；
> 高分辨率重出是**重新采样**，构图会跟着分辨率漂。
> 所以要"给每个角色更多像素"时，正确做法是**先放大已定稿的画面，再在它上面局部重绘**，
> 而不是把提示词丢进大画布重跑一遍。

### 有遮罩时，"裁到主体再画"比"整张大画布画"更管用（2026-09-20 实测）

**遮罩只决定"允许在哪里画"，不决定"主体该多大"。** 这点看本机采样器源码最清楚
（`comfy/samplers.py`）：`out = out * denoise_mask + self.latent_image * latent_mask`
—— 遮罩外一个像素都不动，遮罩内从噪声重画；**画多大完全由模型自己的取景先验决定**。

实测（`task/theme20260920`）：一块占画布 **13.9%** 的遮罩，在全画布 1664×2432 上重绘，
模型只用了其中约 3% 画了个小主体 —— "夕阳大天空"的先验赢了。

**裁到遮罩框**之后，同一个遮罩在画布里占 **35.5%**，主体立刻画满了。而且更快：
裁剪 1494×1060 一次 **87 s**，全画布 1664×2432 一次 **306 s**。

所以这条流程是：**遮罩框 → 裁出来（四周留 48 px 真背景当上下文）→ 单独重绘 → 按软遮罩贴回**。
贴回只在遮罩内部取值，遮罩外与原图逐像素相同，所以裁剪的取景优势不花任何代价。

**但纯平涂的轮廓并不能约束姿势**：人涂的只有外轮廓、没有内部分块，模型只能在这个形状里自由发挥，
出来是一坨读不出人体的东西。**姿势要靠朝向锚点（`view from the side`，见 §四条通用规则 1）或控制图**，
靠"形状"是拿不到的 —— 除非人把块分出来（头发/躯干/四肢各一块颜色），那才是有结构的人手输入。

**而且取景词压不过它**：560×720 上写 `full body` 仍是近景半身；1400×1800 上写 `close-up`
只拉回来一点，远达不到 896 的紧度。**分辨率是比取景词更强的先验。**

实用含义：

1. **要什么取景就选什么分辨率**。别指望 `upper body` / `full body` 去救构图。
2. **高分辨率 ≠ 主体更精细**。镜头拉远会吃掉增益；想让某个主体更细，**裁到它再放大**，而不是整张加大。
3. 耗时随像素近似线性（0.40→2.52 MP ＝ 6.3 倍像素 / 6.8 倍时间）。
4. 验证手法：**固定比例、固定种子、只改边长**，其余一律不动。

证据：`outfit_prompt_lab` 那批对照图（`cmp_res_*`，目录已随标准化清理删除）

> n=1/格。趋势在 4 个分辨率上单调成立；"取景词压不过"这条只有每端 1 张，值得补种子复现后再当硬规则用。

## 存疑：`(keyword:1.2)` 权重语法在本管线**未验证成功**

文档里一直写着这个语法（A1111 风格），`CLIPLoader` 的 type 也是 `stable_diffusion`，理论上该吃。
但 2026-09-17 两次实测都**无法把效果归因给权重**：

- `(giant red ribbon bow in her hair:1.2)` → 结变得巨大，但**飘到了画面上方**
- `(giant ... at the nape of her neck:1.2)` → 位置对了，**尺寸却变回小的**

更省事的解释是：**尺寸跟着"可用空间"走，权重没起作用**，功劳在 `giant` 这个词。
要坐实只差一步对照（同种子、去掉 `:1.2`、只留 `giant`），**目前请把它当作未验证的语法，别依赖它**。
真的需要精确尺寸/位置时，用 §人机协作。

## §人机协作下的提示词（2026-09-17 新增）

当人先在 Photoshop 里手改了图、再由我们做 img2img 重绘时：

**提示词必须仍然描述"人画的那个东西"。** 人画了一团大红在颈后，如果提示词里不提蝴蝶结，
模型会把这团红色**重新解释成别的东西**（红布、随便什么）。

> **人的笔提供形状，提示词提供语义，两者缺一不可。**

其余照旧：保留该视角自己的方位词（`from behind` / `from above`），否则重绘会把角度改掉。

## 局部重绘的两个旋钮：遮罩宽度 × denoise（2026-09-21 实测）

低 denoise 局部重绘里，**"接触感"和"质感"是两个不同的旋钮**，别混：

| 想要的 | 该动的旋钮 | 实测 |
|---|---|---|
| 绳**投在头发上的阴影**、绳压住脸颊、发丝被拨开 | **遮罩宽度** | dilate 28（覆盖 13%）→ 绳平贴、无阴影；dilate 45–70 → 有阴影、有遮挡 |
| 绳的**编股纹理**、圆柱体积 | **denoise** | 同一块 d45 遮罩：0.4 → 仍是平滑宽带；**0.5 → 编股长出来** |

**根因**：`SetLatentNoiseMask` 把**遮罩外的像素逐像素冻结**。模型只能在遮罩内作画 ——
它可以给绳加表面纹理，但**永远无法**让绳在头发上投影、把发丝拨开，因为那些像素被锁住了。
窄带遮罩因此天生做不出"接触感"，而接触感正是"贴上去"与"长在脸上"的区别。

**照做的组合**：遮罩**窄到不碰要保护的特征（眼、牙）**，同时**宽到目标周围留一圈**（约 45 px）；
denoise 给到 **0.5**。本期 A 那张（爱莲）就是这样把口绳做实的。
证据：`preview/a_mask_d45_vs_d70.png`、`a_mouth_d45_vs_d70.png`、`a_d45_denoise_0405.png`。（整理时已删除）

**另一条（用户的判据）**：结构在画面里的**像素尺度越大，越不容易被模型"修正"** ——
所以先放大到交付尺度，再决定要不要重绘。

**第三条（用户 2026-09-21 指出）：denoise 管的是"能改多宽的一片像素"，而这个宽度随画布等比放大。**
`denoise` 是采样进度的比例，不是固定的像素半径 ⇒

1. **画布一换，denoise 就得重标**：同一个 0.2，在 832 宽上能改的像素宽度只有 1664 宽上的一半。
   小图上"没反应"多半是**尺度没对上**，不是数值不对。
2. **目标只有几像素宽时，低 denoise 碰不到它**，遮罩再紧也没用 —— 要么**裁到它**让它占画面的大比例、
   要么提 denoise（代价是结构）。
3. **"加到它动为止"是错的反省方式**：更便宜的做法通常是**裁近一点、denoise 保持低**。

详见 skill `references/local_repaint_bigcanvas.md`。

## 从 LoRA 元数据里挖"权威 tag 表"（2026-09-21 建立）

**最有价值的字段不是 `trainedWords`，而是 `civitai.images[].meta.prompt`** ——
作者生成那张预览图时用的**完整提示词**。它是这个角色的权威 tag 表，`trainedWords` 可能缺项。

```python
m = json.load(open(meta_path, encoding="utf-8"))
for im in (m.get("civitai") or {}).get("images", []):
    print(im["meta"].get("prompt"))
```

实例：橘福福胸前那块木牌（工牌），在 `trainedWords` 的两组词里**都没有**，
只在**预览图 3 的提示词**里以 `lanyard` 出现。
（顺带：本地 LoRA 的 `.safetensors` 头里**没有** `ss_tag_frequency`，拿不到训练 tag 频率表。）

**但"找到词"≠"能压掉"**：`lanyard, id card, name tag, badge, nameplate, tag, neck strap,
cord around neck, hanging ornament` 全进负向也压不掉它 —— **角色先验优先于负向**。
换成运动装（避开原套装）反而掉了。⇒ **换装能解决的事，别指望负向。**

## 人物复原（无 LoRA，只有参考图）：脸"太长 / 不够少女"怎么推（2026-09-24 实测）

给委托方的**自设**做立绘时，底模默认给成年比例、偏长脸。**要更少女，别去写脸型的非 tag 描述，用这一组**：

```
teenage, young girl, (big eyes:1.2), round face, small mouth, soft cheeks
```

＋ 负向 `mature female, long face`

- 三档实测（`oc_commission` 那批探针，目录已随标准化清理删除）：
  只加 `young girl, (big eyes:1.15)` = 温和修正；上面那组 = **明显少女化且保留结构**（用户选用）；
  再叠 `short chin` + `(big eyes:1.25)` = **滑向娃娃 / moe，过度**。
- **主旋钮是眼睛的相对大小**（"脸长"多半是眼睛占脸比例太小），`big eyes` 权重 ~1.2 最稳。
- **颜色不要靠提示词硬推**：写 `desaturated / low saturation` 这类**属性词**会带偏 ——
  char01 把深藏青推成饱和宝蓝、char02 的藕荷粉被推成荧光粉。要用参考图**实际呈现的颜色词**
  （`light purple eyes, pale mauve iris`），差一口气就 **PS 降饱和**（用户 2026-09-24 明确要求）。
- 参考图缺信息时：**先量色再动手**（KMeans 取主色 + 色相筛虹膜/高光，记 hex+HSV；定位不到就把局部裁出来放大
  再打坐标网格），**缺的部分直接问用户**（char02 只给了闭眼图 ⇒ 瞳色只能靠用户口述"红色"）。

## 提交前 checklist

- [ ] 开头有质量词？
- [ ] 顺序对：quality → subject → clothing → action → environment → style？
- [ ] 场景是句子、元素是短语？（Anima）
- [ ] 正向里没有 `no / without / nothing / except`？
- [ ] 所有不想要的东西都在负面里？
- [ ] 换装：目标服装在正向、原服装**及其配套标记**都从正向删掉并进了负面？
- [ ] 负面的服装/材质词用的是**角色 LoRA 的官方原词**？
- [ ] 要赤脚/换鞋：鞋类标记已从正向删除并进负面？
- [ ] 姿势是身体形态词（而不是几何规格），"在不在空中"用 `suspension, midair` 单独声明？
- [ ] 借来的词都是 **danbooru 原生 tag**，没有私有触发词？
- [ ] 只想要一个蝴蝶结 → `bow` 只提了一次，且和颜色+位置锁在一起？
- [ ] 主题词含义已核实？
- [ ] 角色 tag 表是从 `civitai.images[].meta.prompt` 挖的（不只是 `trainedWords`）？
- [ ] 局部重绘：遮罩**窄到不碰眼/牙**、又**宽到目标周围留一圈**（~45 px）？
- [ ] 局部重绘：要长质感就把 denoise 给到 0.5；**只改几何的手改不必重绘**（坑 15）？
- [ ] 局部重绘：denoise 是否**按当前画布重新标过**？它是采样进度的比例，**能改动的像素宽度随画布等比放大** —— 小图上"没反应"多半是尺度没对上，不是数值不对（见 §局部重绘的两个旋钮）？
- [ ] 负面的服装/鞋/材质词是**短表**（长了会互相稀释，坑 16）？
- [ ] 负向压不掉的元素，是否本来就在 LoRA 的默认造型里（坑 14）？
- [ ] 负面 ≤ 2 行？
- [ ] 人物复原：颜色用的是参考的**实际颜色词**（不是 `desaturated` 这类属性词）？
- [ ] 人物复原：参考里的"状态"（脸红 / 汗 / 口水 / 闭眼 / 拘束）全在负面，且没有混进正向？
