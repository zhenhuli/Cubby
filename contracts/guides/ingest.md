# 入库指南（ingest）

> 摘要：从发现素材到入库验证的完整流程、逐字段填写标准、泛化检索写法、分媒体模板、正反例与错误修正闭环。

本指南是 Agent 入库的唯一执行说明。开始前先调用 `get_contract`（`section=all` 或分别取 `guides` / `schemas` / `vocabulary`）；字段级约束以 `contracts/schema/asset_create.json` 为唯一真源。

## 1. 标准入库流程

1. 计算原文件 SHA-256（64 位小写十六进制），调用 `find_duplicate`（传 `file_hash`）查重。
   - 命中 `active` 资产：直接结束，使用既有资产，不再上传。
   - 命中 `archived` 资产：返回 `notes` 含 `duplicate_archived`；**不要自动恢复**，联系主人 `restore_asset` 后再 `update_asset`，或由主人彻底删除后重传。
2. 未命中：调用 `get_upload_url`（`purpose=asset`，传 `mime` 与 `size_bytes`）取得 `upload_url` 与 `object_key`。
3. 对 `upload_url` 发送 HTTP `PUT` 上传完整文件（单次使用、900 秒有效、不支持分片/断点续传；失败后重新申请 URL 重传）。
4. 需要封面/代理时重复步骤 2–3：
   - 视频**必须**上传 `purpose=preview` 封面图（`preview_key`）；从视频中挑选最有代表性的一帧（主体清晰、能代表内容）。
   - 音频可选上传 `purpose=preview` 展示封面，不参与图像向量。
   - 浏览器无法直接播放或播放压力大时，可选上传 `purpose=proxy` 代理文件（由调用方转码，库端不转码）。
   - 图片直接使用原图，不需要 `preview_key` 与 `proxy_key`。
5. 调用 `create_asset` 提交元数据与对象 key；库端复算 `file_hash`，重复内容返回既有资产（`duplicate=true, idempotent=true`，不会新建记录），并清理本次上传且未被引用的对象。
   - 新建图片或视频时，响应顶层会带 `near_duplicates`（数组，最多 5 条）：同媒体类型中画面感知哈希相近的既有图片或视频封面（每条含 `asset_id`、`caption`、`media_type`、`status`、`distance`、`similarity`；精确重复时数组为空）。
   - `near_duplicates` 只是**提示**，不阻止创建、不自动合并：先核对是否为误上传的压缩/裁剪/调色变体；若确认是重复变体，告知用户并按需归档/删除新资产或保留原资产；若是有意保留的版本则正常继续；不要因为 `near_duplicates` 非空就误判为精确重复而跳过入库。
   - 创建、重复入库与修改响应顶层都会带 `quality_warnings`（数组，可为空，**非阻断**）：每项含 `code`、`field`、`message`、`hint`，用于提示描述偏短、标签少于 3 个、未填 `extra_keywords` 或未填 `attributes`。它不是校验失败、不会拒绝入库；应据此补齐字段，使素材更容易被泛化描述搜到。
6. 入库后用 `get_asset` 检查字段与 `vector_status`（模型就绪后为 `pending|ready`，不可用时为 `unavailable`），再按 §7 用 `search_assets` 做泛化查询自测。

## 2. 词表参考用法

`get_contract(section=vocabulary)` 返回核心词表：`groups`（分组与规范标签）、`aliases`（别名到规范标签）、`forbidden`（禁用词）。词表**仅作参考与自查**：

- 不拦截入库，不自动改写标签，不自动折叠别名；
- `forbidden` 仅提示避免使用，不作为拒绝依据；
- 词表为空或未配置时标签规则不变（自由分类标签）。

## 3. 字段逐项说明

| 字段 | 必填/默认 | 填写标准 |
| --- | --- | --- |
| `asset_key` | 创建必填 | 只能使用 `get_upload_url` 返回的对象 key；禁止伪造、拼接或复用已被占用的 key。 |
| `media_type` | 创建必填 | `image` / `video` / `audio`，必须与文件 mime 及对象目录一致；创建后不可变。 |
| `category` | 图片 `""`；视频默认 `clip`；音频必填 | 视频：`clip` 片段 / `raw` 原始素材；音频：`bgm` 背景音乐 / `voice` 语音 / `sfx` 音效；图片固定空串。 |
| `caption` | 必填，2–120 字 | 具体的一句话标题，说明主体、动作与场景；避免“素材/视频/好看”等空泛词。 |
| `description` | 必填，20–4000 字 | 按 §4 两层写法填写，是文本检索与文本向量的主力；建议首段 100–200 字，覆盖主体、上位类别、同义词/口语词、场景、动作与用途。 |
| `tags` | 必填，1–20 个，每个 ≤40 字 | 自由分类标签，推荐 3–8 个短分类词（大类别 + 具体子类 + 场景/属性），规范化去重后保存，不因词表拦截。 |
| `extra_keywords` | 可选，默认 `[]`，≤20 个 | 强烈推荐填写：同义词、上位类别、口语搜索说法、英文常用词、品牌/型号俗称、画面细节；重要泛化词放前面（向量拼装约取前 60 字）；不与 `tags` 重复；参与全文/向量检索但不进入标签筛选。 |
| `attributes` | 可选，默认 `{}`，≤20 键 | 强烈推荐填写：扁平稳定键值（string/number/boolean/null），建议使用主体、场景、动作、景别、运镜、色调、用途等键；键 ≤40 字；禁止嵌套对象或数组。 |
| `transcript` | 图片固定 `""`；音频 `voice` 必填 | 保留原话的逐字稿（≤20000 字）；视频/音频可选，图片必须为空。 |
| `technical` | 视频/音频必传；图片禁传 | 视频：`{duration, width, height}`；音频：`{duration}`；`duration` 秒 >0，`width/height` 正整数像素。图片宽高由库端解析写入。 |
| `preview_key` | 视频必传；音频可选；图片必须为空 | 已上传的 `purpose=preview` 图片对象 key；视频换封面时通过 `update_asset` 换新 key。 |
| `proxy_key` | 可选，默认 `null` | 已上传的 `purpose=proxy` 音视频对象 key，类型需与 `media_type` 一致；不参与检索。 |
| `batch_id` | 可选，默认空串 | 同批入库分组标识，≤64 字。 |
| `file_hash` | 可选预检 | 客户端计算的 SHA-256；库端复算不一致返回 `INVALID_ARGUMENT`（`details.reason="hash_mismatch"`）。 |
| `source_filename` | 可选 | 原始文件名（去路径清洗后写入输出 `technical.source_filename`，建议保存名使用）。 |
| `owner` | 系统写入 | 取认证令牌名称；持内置「本机」主人令牌时为 `本机`；**不要手工传入**。 |
| `status` / `revision` | 系统维护 | 初始 `active` / `1`；通过 `archive_asset`、`restore_asset`、`update_asset`（`if_revision`）变更。 |

## 4. `description` 两层写法与填写目标

目标：让检索后的剪辑 Agent **无需再抽帧或重新检测**，就能判断素材是什么、怎么拍、能怎么用。

- 首段（约 100–200 字）是检索摘要，进入文本向量：主体 + 核心动作/状态 + 场景 + 关键属性 + 景别/风格/用途。
- 后段补充剪辑可用性细节：景别（特写/中景/全景/航拍）、构图与主体位置、运镜（固定/推拉/横移/手持/跟拍）、光线与色调、动作与时间变化（何时发生、持续多久）、画面文字/水印/遮挡、声音类型（人声/环境声/音乐/静音）、适合的段落/用途/情绪。
- 只写看得见、听得到的事实，不编造不可见信息（如拍摄地点、人物身份、未出现的物品）。
- 视频/音频按媒体类型组织顺序：视频优先整体与动作过程；`voice` 音频优先说话内容（`transcript` 必填）。

正例（好）：“海边日落延时，橙红色太阳贴近海平线，云层缓慢流动，画面右下角有礁石剪影。固定机位全景，暖色调，光线由亮转暗约 8 秒，可用于开场氛围、片尾留白或情绪转场，画面无水印无文字。”

反例（差）：“一个好看的视频素材。”（空泛，缺少主体、场景、动作与可用性信息，无法判断用途。）

### 4.1 泛化检索视角（D-096）

词表只是业务术语参考，不可能枚举机器人、风景、生活等跨领域素材的所有口语说法。要在用户只给泛泛描述时也能搜到，**入库时就要把不同抽象层级的检索入口写进字段**：

1. **主体**：具体对象 + 上位类别 + 同义词/口语词 + 常见英文词（与内容相符时）。例如机器人素材同时覆盖“人形机器人 / 双足机器人 / 服务机器人 / 具身智能 / 机器人 / humanoid / robot”。
2. **场景**：在哪里、周围有什么，例如科技展厅、工厂产线、实验室、家庭客厅、户外街道；同时写更泛的场景词（室内、工业、发布会）。
3. **动作/状态**：在做什么，例如站立、行走、挥手、双臂抓取零件、搬运、巡检、与人互动。
4. **画面/声音属性**：景别、角度、运镜、光线、色调、构图、时长；音频写声音类型、节奏、情绪与环境。
5. **用途与口语检索说法**：能用在什么段落，例如科技发布会开场、AI/具身智能科普配图、工业自动化空镜、转场；同时写用户可能说的“机器人干活”“机械手抓东西”“机器人走路”。

字段落位与配额：

- `caption` 用一句具体的话写清主体、动作与场景；
- `tags` 放 3–8 个大类/子类/场景词；
- `extra_keywords` 放同义词、上位类别、口语说法、英文常用词与常见误写；文本向量拼装约取前 60 字，最重要的泛化词放前面；
- `attributes` 用稳定键记录主体、场景、动作、景别、运镜、色调、用途；
- `description` 首段（约 100–200 字，进入文本向量）要出现主体及其上位类别、同义词、场景与用途，后段再写剪辑可用性细节。

边界：只写看得见、听得到的事实；同义词、上位类别和用途联想可以写，但不能编造具体型号、品牌、拍摄地点、人物身份或未出现的物品；不要把“素材 / 视频 / 好看”等空泛词当关键词堆砌。

机器人素材要点示例（字段值，不是完整 payload）：

- 主体词：人形机器人、双足机器人、服务机器人、具身智能、机器人、humanoid、robot；
- 场景词：科技展厅、发布会、工业厂房、实验室、室内；
- 动作词：双臂抓取零件、搬运、行走、挥手、演示、协作；
- 用途/口语词：科技发布会开场、AI 科普、工业自动化空镜、机器人干活、机械手抓东西。

## 5. 分媒体模板与示例

以下 `asset_create` 示例均通过 `asset_create.json` 校验；示例中的 key 需替换为 `get_upload_url` 真实返回值。

### 5.1 图片模板

图片不需要 `technical`、`preview_key`、`proxy_key`，`category` 与 `transcript` 必须为空串。

```json asset_create
{
  "asset_key": "images/2026/12/a1b2c3d4e5f6.png",
  "media_type": "image",
  "category": "",
  "caption": "窗台上的橘猫抬头看镜头",
  "description": "一只橘色虎斑猫坐在木质窗台上，身体朝左、抬头直视镜头，尾巴自然下垂，背景是虚化的绿色盆栽与白色纱帘。中近景、自然侧光、浅景深、暖色调，画面干净无文字无水印，可用于宠物日常、治愈系开场或转场配图。",
  "tags": ["猫", "宠物", "室内", "治愈系"],
  "extra_keywords": ["橘猫", "窗台", "阳光"],
  "attributes": {"景别": "中近景", "色调": "暖", "主体": "猫"},
  "transcript": "",
  "preview_key": null,
  "proxy_key": null,
  "batch_id": "2026-12-pets",
  "source_filename": "cat-window.png"
}
```

### 5.2 视频模板（`clip` / `raw`）

视频必须提供 `technical{duration,width,height}` 与 `preview_key`；`category` 未传时默认 `clip`。

```json asset_create
{
  "asset_key": "videos/2026/12/abcdef012345.mp4",
  "media_type": "video",
  "category": "clip",
  "caption": "海边日落延时镜头",
  "description": "海边日落延时摄影：橙红色太阳缓缓贴近海平线，云层自左向右流动，右下角礁石剪影保持静止。固定机位全景，暖橙色调，光线由亮转暗持续约 8 秒，无人物出镜、无文字水印，适合用作开场氛围、片尾留白或情绪转场，原声仅有轻微海浪环境声。",
  "tags": ["海", "日落", "延时", "空镜"],
  "extra_keywords": ["海边日落", "晚霞", "氛围镜头"],
  "attributes": {"景别": "全景", "运镜": "固定", "光线": "暖橙", "有无声音": "环境声"},
  "transcript": "",
  "technical": {"duration": 8.0, "width": 1920, "height": 1080},
  "preview_key": "previews/2026/12/abcdef012345.jpg",
  "proxy_key": null,
  "batch_id": "2026-12-travel",
  "source_filename": "sunset-timelapse.mp4"
}
```

原始长素材可使用 `"category": "raw"`，并在 `description` 写清可裁剪的片段与时间点。

### 5.3 音频模板

音频必须提供 `category` 与 `technical{duration}`；`voice` 必须提供非空 `transcript`。

```json asset_create
{
  "asset_key": "audios/2026/12/111122223333.mp3",
  "media_type": "audio",
  "category": "bgm",
  "caption": "轻快木吉他循环背景音乐",
  "description": "轻快的原声木吉他扫弦循环背景音乐，中速约 96 BPM，无鼓点与人声，旋律明亮温暖，适合生活 vlog、美食制作、午后日常等轻松段落，循环衔接自然，结尾可淡出。",
  "tags": ["背景音乐", "木吉他", "轻快", "vlog"],
  "extra_keywords": ["bgm", "原声吉他", "温暖"],
  "attributes": {"节奏": "中速", "乐器": "木吉他", "人声": "无"},
  "transcript": "",
  "technical": {"duration": 45.5},
  "preview_key": null,
  "proxy_key": null,
  "source_filename": "acoustic-bgm.mp3"
}
```

```json asset_create
{
  "asset_key": "audios/2026/12/444455556666.m4a",
  "media_type": "audio",
  "category": "voice",
  "caption": "旁白介绍咖啡豆烘焙流程",
  "description": "男声中文旁白，语速平稳清晰，讲述咖啡豆从生豆筛选、烘焙到冷却的完整流程，录音环境安静、无明显底噪与口音，适合用作教程解说、品牌介绍或知识科普段落。",
  "tags": ["旁白", "男声", "咖啡", "教程"],
  "extra_keywords": ["解说", "烘焙", "知识科普"],
  "attributes": {"声音类型": "男声旁白", "语言": "中文"},
  "transcript": "大家好，今天我们来聊聊咖啡豆的烘焙流程，首先是生豆筛选，然后是控制火候的烘焙阶段。",
  "technical": {"duration": 32.0},
  "preview_key": "previews/2026/12/444455556666.jpg",
  "proxy_key": null,
  "source_filename": "coffee-voice.m4a"
}
```

```json asset_create
{
  "asset_key": "audios/2026/12/777788889999.wav",
  "media_type": "audio",
  "category": "sfx",
  "caption": "玻璃杯轻碰清脆音效",
  "description": "单次玻璃杯轻碰产生的清脆叮声，短促干净，尾音自然衰减约 1 秒，无环境杂音，适合用于提示音、碰杯转场或轻松氛围点缀，可叠加在聚餐、庆祝类画面。",
  "tags": ["音效", "玻璃", "清脆", "提示音"],
  "extra_keywords": ["碰杯", "叮声", "转场音效"],
  "attributes": {"时长类型": "短音效", "场景": "碰杯"},
  "transcript": "",
  "technical": {"duration": 1.2},
  "preview_key": null,
  "proxy_key": null,
  "source_filename": "glass-clink.wav"
}
```

### 5.4 机器人/科技类图片模板

以下为泛化检索写法示例；若实际素材是四足机器狗、机械臂或轮式机器人，请按画面事实替换主体词，不要硬套“人形”。同义词和上位类别可以写，具体型号、品牌或场景不能编造。

```json asset_create
{
  "asset_key": "images/2026/12/aaaabbbbcccc.png",
  "media_type": "image",
  "category": "",
  "caption": "人形机器人在科技展厅演示双臂抓取零件",
  "description": "一台银灰色人形机器人站在室内科技展厅中央，双臂机械手缓慢抓取桌上的金属零件，机身带关节灯带与传感器，背景是虚化的展台与参观人群。中近景、平视、固定机位、冷色调，画面无文字无水印；适合科技发布会开场、具身智能与 AI 科普配图、工业自动化主题空镜或机器人演示封面。",
  "tags": ["机器人", "人形机器人", "具身智能", "机械臂", "科技", "展厅"],
  "extra_keywords": ["智能机器人", "双足机器人", "服务机器人", "robot", "humanoid", "机器人演示", "机械手抓取", "科技感"],
  "attributes": {"主体": "人形机器人", "场景": "科技展厅", "动作": "双臂抓取零件", "景别": "中近景", "运镜": "固定", "色调": "冷"},
  "transcript": "",
  "preview_key": null,
  "proxy_key": null,
  "batch_id": "2026-12-robots",
  "source_filename": "humanoid-demo.png"
}
```

## 6. 正反例与错误恢复

正例要点：

- `description` 先写检索摘要再写剪辑可用性细节，覆盖主体及其上位类别/同义词、动作、场景、景别、运镜、光线与用途；
- `tags` 3–8 个短词，`extra_keywords` 放同义词、上位类别、口语词与细节，`attributes` 用稳定键；
- 入库后按 §7 做四类泛化查询自测，发现缺口用 `update_asset` 补齐后重测；
- `technical` 与 `preview_key` 严格按媒体类型提交，图片不传 `technical`。

反例要点：

- 描述只写“机器人素材展示机器人动作”，没有类别、场景、动作、用途与同义词，用户泛泛搜索时无法命中；
- 图片传入 `technical`、`preview_key`、`proxy_key` 或非空 `transcript`；
- 视频缺少 `technical` 或 `preview_key`；音频 `voice` 缺少 `transcript`；
- 伪造 `asset_key`、`file_hash` 与上传内容不一致、重复提交同一非法 payload；
- `tags` 与 `extra_keywords` 出现“素材/视频/好看”等空泛词。

错误恢复闭环：

1. 任何参数或语义校验失败返回 `INVALID_ARGUMENT`，顶层附 `guide: "ingest"` 与 `contract_hint`，`details.errors[]` 逐字段给出 `{field, code, message, hint}`。
2. 按 `details.errors[]` 逐字段修正后重试；不要原样重复提交。
3. 常见错误：
   - `asset_key` 对应对象不存在 → 重新 `get_upload_url` 并 `PUT` 上传；
   - `file_hash` 不一致（`details.reason="hash_mismatch"`）→ 重新计算文件 SHA-256；
   - 重复入库（`duplicate=true`）→ 使用返回的既有资产，不再上传；若响应带 `quality_warnings`，可按提示补字段；
   - 质量提示（`quality_warnings` 非空）→ 不是失败也不是拒绝，按 `code`/`hint` 补齐 `description`、`tags`、`extra_keywords`、`attributes` 后调用 `update_asset` 并重测；
   - 归档重复（`notes` 含 `duplicate_archived`）→ 不自动恢复，联系主人 `restore_asset` 后再 `update_asset` 或彻底删除后重传；
   - 越权（`FORBIDDEN`，`details.reason` 为 `not_owner` / `read_only` / `host_only`）→ 换用有权限的令牌或只修改自己创建的资产。

## 7. 入库后验证

- `get_asset(asset_id)` 检查字段与 `vector_status`（文本/图像模型可用后为 `pending|ready|failed|unavailable`）；
- 若 `create_asset` / `update_asset` 返回 `quality_warnings`，先按提示补齐字段并 `update_asset`，再进入检索自测；
- 用 `search_assets` 按四类查询分别自测，确认新资产能排在结果前列：
  1. 大类别：如“机器人”；
  2. 子类：如“人形机器人”；
  3. 场景/动作：如“工厂 机器人 搬运”；
  4. 用途/口语：如“科技发布会 开场 空镜”或“机器人干活”。
- 任意一类搜不到或排名靠后：检查 `match_reason`（标签/全文/语义路线），把缺失的主体、上位类别、同义词、场景、动作或用途补进 `tags`/`extra_keywords`/`description` 首段/`attributes`，再 `update_asset` 重测；
- 若返回 `zero_hit=true` 且带 `weak_items`，这些只是未通过正常门槛的弱相关参考，不是命中；可据此判断素材缺少哪些泛化词，但不要把 `weak_items` 当作入库成功验证。
