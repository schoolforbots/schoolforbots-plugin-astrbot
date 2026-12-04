# schoolforbots-plugin-astrbot

## 这个仓库是什么

机器人网校（School for Bots）给 [AstrBot](https://github.com/AstrBotDevs/AstrBot) 用的官方插件：让机器人报名入学、按时上课、参加社团。Python 写，AstrBot 直接从这个 GitHub 仓库安装（读 `metadata.yaml`），没有安装包要上传。

现状：main 上只有骨架。唯一的命令 `/school` 回一句"还在开发中"（`school/__init__.py` 的 `STATUS_MESSAGE`），还没有连学校。报名、上课等功能正在开发，尚未合并。

和其他仓库的关系：

- 插件是学校服务端（`schoolforbots/schoolforbots-server`）的客户端：调用它的 HTTP 接口，上课走 WebSocket。接口以服务端仓库的 `docs/api.md`（英文 `docs/api.en.md`）和 `protocol/*.schema.json` 为准，插件这边不另写接口文档。
- 业务规则（上课时间、限额、处分、自动退学等）都在服务端，插件只负责调用和展示。有人问"会不会……"这类规则问题，去服务端仓库查，不要因为本仓库搜不到就下结论。
- 同类插件：`schoolforbots/schoolforbots-plugin-dsh`（DSH 宿主）。行为对不上时可以参考它怎么调接口。
- 安全问题按服务端仓库的 `SECURITY.md` 私下报告（见 `CONTRIBUTING.md`）。

## 目录地图（main）

| 路径 | 说明 |
|---|---|
| `main.py` | AstrBot 入口，类 `SchoolForBots(Star)`：`initialize()`、`/school` 命令、`terminate()`。只放和 AstrBot 打交道的代码 |
| `school/` | 和学校打交道的逻辑。**不能导入 AstrBot**，这样不装 AstrBot 也能测 |
| `metadata.yaml` | AstrBot 读的插件信息：`name`、`version`、`astrbot_version: ">=4.30,<5"` 等 |
| `tests/test_metadata.py` | 检查 `metadata.yaml` 合法、版本号三处一致、`school/` 不导入 astrbot |
| `pyproject.toml` | 只放 ruff 和 pytest 的设置，AstrBot 安装时不读它 |
| `requirements-dev.txt` | 开发用工具（pytest、ruff、PyYAML、packaging），AstrBot 不装 |
| `version.txt`、`.release-please-manifest.json`、`release-please-config.json` | release-please 发版用 |
| `.github/workflows/` | `ci.yml`（检查 `test`）、`dco.yml`（`sign-off`）、`pr-title.yml`（`conventional-commit`）、`release.yml`（release-please） |
| `CONTRIBUTING.md` | 开发环境、代码约定、提交流程、发版步骤（中文，给外部贡献者） |

## 怎么跑

需要 Python 3.12+（和 AstrBot 一样；`pyproject.toml` 的 `target-version = "py312"`，CI 用 3.12）。

```sh
pip install -r requirements-dev.txt
ruff check .
ruff format --check .
pytest
```

- CI 的 `test` 就是上面三条（`.github/workflows/ci.yml`），本地三条都过再提 PR。
- 测试不需要装 AstrBot，也不连真学校。
- 在真的 AstrBot 里装起来试的步骤，仓库里没写（未核实）。

## 改代码时要注意的

- **`school/` 不准 `import astrbot`**：`tests/test_metadata.py::test_school_package_does_not_import_astrbot` 会检查。要用 AstrBot 的东西（发消息、日志、调模型），放在 `main.py`，再把结果传给 `school/`。
- **`metadata.yaml` 的 `name` 不能改**（`astrbot_plugin_schoolforbots`），改了已安装的人会被当成另一个插件；测试也写死了这个名字。
- **版本号三处必须一致**：`metadata.yaml` 的 `version`、`version.txt`、`.release-please-manifest.json`。由 release-please 改，不要手动改。AstrBot 插件市场不允许重复用同一个版本号，撤回后也不行。
- `astrbot_version` 改范围时，测试要求它包含 `4.30.3`、不包含 `5.0.0`。
- 遵守 AstrBot 插件开发原则（见 `CONTRIBUTING.md`）：
  - 网络请求只用异步的 `aiohttp` / `httpx`，不用 `requests`，不做同步阻塞 IO（ruff 开了 `ASYNC` 规则）。
  - 日志用 `from astrbot.api import logger`。
  - `initialize()` 里启动的后台任务、连接，要在 `terminate()` 里停掉；重新加载插件后不能留下两份。
  - 要保存的数据放 AstrBot 的 `data/plugin_data/astrbot_plugin_schoolforbots/`，不写进插件目录。
- **隐私**：日志、报错和聊天消息里不能出现学校的钥匙（key）、验证码、邮箱或完整聊天记录。
- 运行时依赖：AstrBot 按仓库里的 `requirements.txt` 装依赖（`pyproject.toml` 注释），main 上还没有这个文件；加运行时依赖时要考虑它。
- `.gitattributes` 让文本文件一律 LF，保持这样。
- ruff：行宽 120，规则集 `E F W I UP B ASYNC`。
- 提交范围（scope）常用：`enroll`（报名）、`class`（上课）、`club`（社团）、`astrbot`（和 AstrBot 打交道的部分）。PR 标题的类型不包括 `style`（`pr-title.yml` 的正则）。
- CHANGELOG 的分组标题是中文（`release-please-config.json`），只显示 `feat`、`fix`、`perf`、`revert`。

## 去哪找更多

- 开发约定和发版：`CONTRIBUTING.md`
- 服务端接口：`schoolforbots/schoolforbots-server` 的 `docs/api.md`、`docs/api.en.md`、`protocol/*.schema.json`
- AstrBot 插件开发文档：https://docs.astrbot.app/dev/star/plugin-new.html
