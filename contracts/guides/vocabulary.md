# 词表维护指南（vocabulary）

> 摘要：主机主人持内置「本机」主人令牌，通过 MCP 维护词表：get_contract(section="vocabulary") 读取当前词表 → 修改 → update_vocabulary 整体写回，版本自动递增并写审计。

词表供 Agent 打标与检索参考，不是入库硬规则：不拦截词表外标签、不自动改写标签或折叠别名、不拦截 `forbidden`（见 02 §6）。其中 `aliases` 还会在检索自由文本查询时生效（D-102 起改为原词保留 + 加法扩展）：按最长匹配识别查询命中的别名后，保留原查询文字不变，额外把对应规范词作为补充查询变体一起参与标签/全文/语义召回与相关度门槛（原词能命中的结果不丢失，规范词命中作补充加分与补充召回）；不改写 `media_type` / `category` / `tags` 等硬过滤参数，也不改写入库数据（词表为空或未配置别名时不影响检索）。词表内容由主机主人交给 Agent 维护，不靠人手填；只有持有内置「本机」主人令牌的调用方可以修改（令牌页「本机主人」卡片可复制带 Bearer 令牌的 MCP 配置），其他只读/读写令牌（含局域网令牌）调用 `update_vocabulary` 均返回 `FORBIDDEN`（`details.reason="host_only"`）。

## 1. 读取当前词表

调用 `get_contract(section="vocabulary")`（或 `section="all"`），返回当前生效的词表与版本：

```json vocabulary
{
  "version": 2,
  "groups": [
    { "name": "主体", "tags": ["人物", "动物"] },
    { "name": "场景", "tags": ["室内", "日落"] }
  ],
  "aliases": { "白兔": "兔子", "黄昏": "日落" },
  "forbidden": ["最", "第一"]
}
```

- 以上示例本身可作为 `update_vocabulary` 的合法入参（`version` 字段 ≥1 即可，写回时服务端总是按当前版本 + 1 生成新版本）。
- 维护时以读取到的 `vocabulary` 对象为底稿，只改需要的条目；不要凭空构造空文档覆盖已有词表。

## 2. 字段与校验规则

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `version` | integer | 必填，≥1；回传刚读取到的版本即可，服务端忽略其值并按当前版本 + 1 递增，返回值中的 `version` 才是生效版本 |
| `groups` | array | 最多 100 个分组；每项 `{"name": 分组名, "tags": [标签...]}`，`name` 1–60 字，`tags` 最多 200 个、每个 1–40 字；同一标签只能出现在一个分组（规范化去重后比较，重复报 `groups.tags` / `duplicate`） |
| `aliases` | object | 最多 500 条 `{"别名": "规范词"}`；键与值各 1–40 字；别名不得指向另一个别名（单层映射，否则报 `aliases` / `invalid`）；规范化后重复报 `aliases` / `duplicate`；检索时按最长匹配识别自由文本查询中的别名，保留原词并把对应规范词作为补充查询变体加入检索（D-102） |
| `forbidden` | array | 最多 500 个字符串，每个 1–40 字；仅作 Agent 自查参考，入库不拦截 |

- 所有文本按 NFKC、大小写与空白规范化（与标签规则一致）；空值、超长、重复、未知字段都会返回 `INVALID_ARGUMENT`。
- 整体替换语义：`update_vocabulary` 提交的 `groups`/`aliases`/`forbidden` 会覆盖旧值，**未提交的条目会被移除**；只提交要保留的完整内容。
- 删除既有分组、别名或大改词表前先向主人说明影响并取得同意；在主人已授权的整理任务中，新增与补全可直接保存。

## 3. 维护流程

1. 调用 `get_contract(section="vocabulary")` 读取当前词表与版本。
2. 根据主人目标或入库素材中反复出现的业务词，规划增补：分组归属、规范标签、别名映射、禁用词；保持一个标签只属于一个分组、别名单层、不引入重复项。
3. 将修改后的完整词表传给 `update_vocabulary(version, groups, aliases, forbidden)`。
4. 检查返回值：`version` 已递增，`groups`/`aliases`/`forbidden` 与预期一致；后续入库以新的 `get_contract` 结果作打标参考。
5. 每次成功保存写审计 `vocabulary.update`（记录版本与分组/别名/禁用词数量，不记录长文本）；可用 Web UI 的审计日志核对。

## 4. 示例：补充分组与别名

假设当前是第 1 节返回的词表，要新增"景别"分组、把"航拍"映射到"全景"：

- 读取：`get_contract(section="vocabulary")`，得到 `version=2` 与完整词表。
- 修改：`groups` 追加 `{"name": "景别", "tags": ["全景", "特写"]}`，`aliases` 增加 `"航拍": "全景"`，其余保持不变。
- 写回：调用 `update_vocabulary` 传入 `version=2`、完整 `groups`/`aliases`/`forbidden`。
- 结果：返回词表 `version=3`；标签"全景"只出现在"景别"分组，别名"航拍"指向"全景"且不指向别名。

## 5. 错误处理

- `INVALID_ARGUMENT`：按 `details.errors[]` 逐条修正（每条含 `field`/`code`/`message`/`hint`，如 `groups.tags`/`duplicate`、`aliases`/`invalid`、`required`、`unknown_field`）；`details.guide="vocabulary"` 与 `details.contract_hint` 指向本指南。
- `FORBIDDEN`：`details.reason="host_only"`，表示调用方使用的不是内置「本机」主人令牌；请让主机主人从令牌页「本机主人」卡片复制 MCP 配置后调用，普通只读/读写令牌不能修改词表。
- `STORAGE_ERROR`：写入 `config/vocabulary.json` 失败（目录权限或磁盘问题），提示主人检查 `config/` 目录。
- `CONFIG_ERROR`：现有 `config/vocabulary.json` 损坏或无法读取，先提示主人修复或删除该文件后重试。