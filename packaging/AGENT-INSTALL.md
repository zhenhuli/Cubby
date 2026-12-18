# Cubby Agent 安装说明（轻量安装套件）

本套件面向 Agent：环境检测、依赖安装、启动、停止、切换模式都由 Agent 执行；人只面对 WebUI 窗口（窗口在即服务在，关闭窗口即停止服务）。

## 套件内容

- `cubby_library-<版本>-py3-none-any.whl`：Cubby 程序包
- `install.py`：安装脚本（只用 Python 标准库，可重复执行）
- `AGENT-INSTALL.md`：本说明
- `cubby.ico`：快捷方式图标

## 前置条件

- Python 3.11 及以上（脚本会检测；版本不足时按 `python.install_hint` 安装后再检测）

## 标准流程

1. 解压套件到任意目录，进入套件目录。
2. 检测环境（不修改任何文件）：

   ```text
   python install.py --check --json
   ```

   - `ok` 为 true：继续。
   - `python.ok` 为 false：按 `python.install_hint` 安装 Python 后重新检测。
3. 安装（建 venv、装依赖、生成启动器与快捷方式）：

   ```text
   python install.py --json
   ```

   - 成功后读取报告里的 `cli` 字段作为后续命令入口（Windows 为 `<安装根>\launchers\cubby.cmd`，macOS 为 `<安装根>/launchers/cubby`）。
   - pip 先用默认源，失败会自动回退清华镜像；仍失败可用 `--index-url <镜像地址>` 重试。
4. 拉取模型（可选，首次较慢；失败不阻塞安装，检索自动降级）：

   ```text
   python install.py --json --pull-models
   ```

   也可以单独执行 `<cli> models pull all`。
5. 启动：

   ```text
   <cli> start --json
   ```

   - 返回 `running=true`、`mode`、`local_url`、`lan_urls`、`mcp_local_url`、`pid`。
   - 启动即弹出 WebUI 应用窗口；**关闭窗口即停止服务**。

## 常用控制命令

以下命令都使用安装报告里的 `cli` 入口，均支持 `--json`：

- 查看状态：`<cli> status --json`
- 停止服务：`<cli> stop --json`（等价于关闭 WebUI 窗口）
- 重启服务：`<cli> restart --json`
- 切换模式：`<cli> mode lan --json`（局域网）或 `<cli> mode local --json`（仅本机）；运行中会原地重启，窗口保持打开

## 目录与数据

- 默认安装根：Windows `%LOCALAPPDATA%\Cubby`；macOS `~/Library/Application Support/Cubby`；Linux `~/.local/share/Cubby`（可用 `--install-root` 覆盖）。
- 安装根下：`venv/`（依赖）、`home/`（运行数据：data/config/logs/models）、`launchers/`（启动器）、`install-state.json`。
- 升级：用新套件里的 `install.py --json` 重新执行即可，`home/` 数据保留。

## 模式说明

- `local`（仅本机）：只监听 `127.0.0.1`，本机主人免登录。
- `lan`（局域网）：监听 `0.0.0.0`，同事用局域网地址加访问令牌访问；Windows 首次可能需要在防火墙提示中允许专用网络访问。
- 人也可以在本机 WebUI 的“服务设置”页切换模式（仅本机主人可见）。

## 故障处理

- 安装失败：读报告的 `error` 与 `hint`，修正后重试（脚本幂等）。
- 依赖安装失败：检查网络或代理，或换 `--index-url` 镜像源。
- 启动失败：执行 `<cli> doctor --json` 与 `<cli> status --json`，把输出一并反馈。
- 重复执行 `install.py` 会复用 venv，并更新依赖、启动器与快捷方式。

## 注意

- 不要删除或改动 `home/` 下的业务数据；卸载时先停止服务再删除安装根。
- 不要把访问令牌写入日志或公开渠道。