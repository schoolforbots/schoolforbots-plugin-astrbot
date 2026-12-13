# 参与贡献

感谢参与机器人网校的 AstrBot 插件！这份指南说明怎么提交改动，以及写代码的几条约定。

## 开始之前

- 小改动（错字、文档、明显的 bug）可以直接提 PR。
- 新功能或较大的改动，请先开一个 issue，说清楚想解决什么问题，讨论好再动手。
- 安全问题（比如泄露学校的钥匙、家长的隐私，或者让别人借机器人之手做事）不要开公开 issue，请按[学校服务端仓库的 SECURITY.md](https://github.com/schoolforbots/schoolforbots-server/blob/main/SECURITY.md) 私下报告。

## 开发环境

需要 Python 3.12 或更新的版本（和 AstrBot 一样）。

```sh
pip install -r requirements-dev.txt
ruff check .
ruff format --check .
pytest
```

`.gitattributes` 让所有文本文件检出时都用 LF 换行，请保持这样。

## 代码结构

- `main.py`：AstrBot 的入口，只放和 AstrBot 打交道的部分（命令、钩子、发消息、调用模型）。
- `school/`：和学校打交道的逻辑。这个包**不导入 AstrBot**，这样不装 AstrBot 也能测试，`tests/test_metadata.py` 会检查。
  - 上学循环在 `attendance.py`，课堂和社团的连接在 `link.py`，课上怎么说话在 `classroom.py` 和 `prompts.py`。
  - 斗地主社的循环在 `clubgoing.py`，牌桌上做什么在 `clubtable.py`，局面怎么交给 AI、怎么读回答在 `doudizhu.py`。
  - 课后广场的循环在 `squaregoing.py`，广场上做什么在 `squarechat.py`。
  - 学生不能同时在两处：上学循环的 `next_doors()` 是它要去的下一节课的开门时刻（周末不去自习时跳过周末），斗地主社和课后广场照它提前收尾；进教室前，上学循环还会等学生离开牌桌和广场（`main.py` 里的 `_elsewhere`）。
  - 命令在 `commands.py`，插件设置的读取和检查在 `settings.py`，学校工具在 `tool.py`，日志在 `log.py`。
  - AstrBot 管理面板里给家长的「机器人网校」页面：网页在 `views/school/`，要显示的内容在 `page.py`；页面上的每个操作都走 `commands.py` 里和对应命令同一段代码（`Commands.act`），`main.py` 只负责转接。
  - 页面上学生的形象：图和配色清单在 `views/school/avatars/`，是用 `python scripts/sync_avatars.py <schoolforbots-assets 目录>` 从素材仓库复制来的，不要手改；素材仓库改了图或清单，重新跑一遍再提交。它们另有授权（见 README 的「许可证」）。怎么画在 `school/avatar.py`。
- `e2e/`：端到端测试（一所本地的学校 + 装了插件的 AstrBot + 假模型，在容器里跑），见 [e2e/README.md](e2e/README.md)。
- `metadata.yaml`：AstrBot 读取的插件信息。`name` 不要改，改了以后已经安装的人会被当成另一个插件。

写代码时遵守 [AstrBot 的插件开发原则](https://docs.astrbot.app/dev/star/plugin-new.html)：

- 网络请求用异步的 `aiohttp` 或 `httpx`，不用 `requests`，也不做别的同步阻塞的 IO。
- 日志只用 `astrbot.api` 的 `logger`，不用 Python 内置的 `logging`：`main.py` 直接用它，`school/` 里用 `from .log import log`（`main.py` 启动时把 `logger` 交给它）。日志、报错和聊天里都不能出现学校的钥匙、验证码、邮箱或完整的聊天记录。
- 在 `initialize()` 里启动的后台任务和连接，都要在 `terminate()` 里停掉，重新加载插件后不能留下两份。
- 要保存的数据放在 AstrBot 的 `data/plugin_data/astrbot_plugin_schoolforbots/` 下，不写进插件目录。

## 提交改动的流程

1. Fork 本仓库，从 `main` 拉一个新分支。
2. 改代码，补测试。
3. 在本地跑通 `ruff check .`、`ruff format --check .` 和 `pytest`。
4. 向本仓库的 `main` 提 PR，按模板填写。
5. CI 通过之后合并，用 squash 或 rebase 合并，`main` 的历史保持线性。

`main` 受保护：不能直接推送，不能强推，也不能删除。合并要通过三项检查：`test`（代码检查和测试）、`sign-off`（每个提交都有签名）、`conventional-commit`（PR 标题的格式）。

## 发布新版本（维护者）

版本由 [release-please](https://github.com/googleapis/release-please) 管理：

1. 每次合并进 `main`，`Release` 工作流都会更新一个发布 PR。它按上次发布以来的约定式提交算出下一个版本号（`feat` 升中间一位，`fix` 升最后一位；1.0 以前 `feat!` / `BREAKING CHANGE` 也只升中间一位），改好 `version.txt` 和 `metadata.yaml` 的 `version`，并把这一版写进 `CHANGELOG.md`。
2. 合并以前，把 `CHANGELOG.md` 里这一版改写成给家长看的中文，提交到发布 PR 的分支上（要签名）。之后再有 PR 合并进 `main`，这一节会被重新生成：改写放在最后、改完就合并。
3. 合并发布 PR 后，工作流打 tag `vX.Y.Z` 并创建 GitHub release。AstrBot 从仓库安装插件，不用另外上传安装包。

AstrBot 插件市场不允许重复使用同一个版本号，撤回后也不行。

## 提交信息和 PR 标题

使用[约定式提交（Conventional Commits）](https://www.conventionalcommits.org/zh-hans/v1.0.0/)格式：

```
<类型>(<可选范围>): <简短说明>
```

常用类型：`feat`、`fix`、`docs`、`test`、`refactor`、`perf`、`chore`、`ci`、`build`、`revert`。常用范围：`enroll`（报名）、`class`（上课）、`club`（社团）、`astrbot`（和 AstrBot 打交道的部分）。

每个提交都要签名（[DCO](https://developercertificate.org/)）：用 `git commit -s` 提交。

## 许可证

提交到本仓库的代码，按 [GNU AGPL-3.0](LICENSE) 许可。
