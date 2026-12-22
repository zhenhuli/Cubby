# 巡检指南（inspect）

> 摘要：主机主人持内置「本机」主人令牌，通过 MCP 或 Web UI 巡检存量资产：空查询翻页 → get_asset 检查 → 人确认 → update_asset 修订。

巡检面向主机主人（持内置「本机」主人令牌；令牌页「本机主人」卡片可复制 MCP 配置，桌面入口与自动打开的浏览器已自动登录）。所有访问都需要有效凭证，回环地址同样需要令牌；写权限令牌只能修改 / 归档 / 恢复 `owner` 等于自身令牌名的资产，只读令牌不可修改，彻底删除只接受内置「本机」主人令牌。

## 1. 巡检前置

1. 调用 `get_contract(section="all")` 获取字段规范、Schema 与词表摘要，必要时取 `guides` 中的 `ingest` 全文核对填写标准。
2. 调用 `library_health` 查看资产总数、分类分布、`videos_missing_preview`、`vocabulary_configured` 与向量状态，优先处理缺失项。

## 2. 逐页列出资产

调用 `search_assets` 使用**空查询 + 分页/过滤**即资产列表（不触发全文/向量检索）：

- 翻页：`limit`（建议 20–50）与 `offset` 递增，直到取完 `total`；
- 可按 `media_type`、`category`、`tags`、`status`（`active` / `archived`）、`owner`、`batch_id` 过滤；
- 列表项包含完整资产字段与 `vector_status`；记录需要复核的 `asset_id` 与 `revision`。

## 3. 逐条检查

对候选资产调用 `get_asset(asset_id)`，核对：

- `caption` 是否具体一句话；`description` 是否按两层写法覆盖主体、动作、场景、景别、运镜、光线与用途，避免空泛词，并在首段覆盖主体上位类别、同义词/口语词与用途；
- `tags` 是否 3–8 个准确短词（覆盖大类和具体子类）；`extra_keywords` 是否补充了同义词、上位类别、口语说法或英文常用词，且不与 `tags` 重复；`attributes` 是否用稳定键记录主体/场景/动作/景别/用途；
- 视频是否 `preview_key` 非空且封面有代表性；`technical{duration,width,height}` 是否与文件一致；
- 音频 `category` 是否准确，`voice` 是否具备 `transcript`；
- 图片是否误传 `technical` / `preview_key` / `proxy_key` / 非空 `transcript`；
- `owner`、`batch_id`、`attributes` 是否符合团队约定。

泛化检索可搜性检查（D-096）：以用户可能的口语/泛化视角试搜四类查询——大类别（如“机器人”）、子类（如“人形机器人”）、场景/动作（如“工厂 机器人 搬运”）、用途/口语（如“科技发布会 开场 空镜”）。搜不到或排名靠后时记录缺口，并查看零命中响应中的 `weak_items` 作为参考；补齐主体上位词、同义词、场景、动作或用途后再测。

## 4. 人工确认与修订

1. 将检查结论与建议修改字段交人确认，不擅自大改语义或批量覆盖。
2. 人确认后调用 `update_asset(asset_id, {待改字段, "if_revision": 当前 revision})`：
   - 仅提交要修改的字段；未知/不可变字段（如 `technical`、`asset_key`、`media_type`、`file_hash`、`owner`）会被拒绝；
   - `if_revision` 不匹配返回 `REVISION_CONFLICT` 与 `details.current_revision`，重新 `get_asset` 后重试；
   - 越权返回 `FORBIDDEN`（`details.reason` 为 `not_owner` / `read_only` / `host_only`）。
3. 修改成功后 `revision` 加 1，`updated_at` 更新，审计记录 `asset.update`（记录改变字段名与旧值摘要），FTS 同事务重建；响应顶层 `quality_warnings` 是泛化检索质量软提示（非阻断），若仍提示描述偏短、标签少于 3 个、缺少 `extra_keywords` 或 `attributes`，按 `hint` 继续补全并重测四类泛化查询。

## 5. 归档与彻底删除

- 不再使用的资产先 `archive_asset`（软删除，保留对象与向量，默认不出现在检索/列表）；恢复用 `restore_asset`。
- 彻底删除仅主机主人可执行：资产必须已归档，并调用 `delete_asset(asset_id, confirm_asset_id=asset_id)` 二次确认；删除不可恢复，仅清理未被其他资产引用的对象。
- 删除前先 `find_duplicate` 或 `search_assets` 确认没有可复用副本。

## 6. 错误处理

- `NOT_FOUND`：资产已被彻底删除或 ID 错误；
- `INVALID_ARGUMENT`：字段值不符合 Schema 或跨字段规则，按 `details.errors[]` 修正；
- `FORBIDDEN`：权限不足，改用具备资产归属的写令牌，或由主机主人使用内置「本机」主人令牌。
