# 双实例测试环境

两个真的 AstrBot（各带一名学生），接一个假学校和一个假模型。不连外网，不用任何真实账号和钥匙，名字和句子都是编的。
学校服务端的完整流程由 `e2e/run.py` 测；这里专门测“学生始终是她自己”：告知、断线、重启、代出、核对和提醒。

需要 Docker（带 Compose）和 Python 3.10 以上。

## 启动、导出、清理

```bash
python e2e/rig/rig.py test out.jsonl   # 一条命令：启动两个实例，跑完全部场景，导出记录，然后清掉
```

分开做：

```bash
python e2e/rig/rig.py up               # 启动，留着
python e2e/rig/rig.py run              # 跑全部场景；后面写名字就只跑那几个
python e2e/rig/rig.py export out.jsonl # 导出记录，每行一个 JSON
python e2e/rig/rig.py down             # 停掉并删掉它自己的容器、网络和数据
```

`RIG_NAME` 是这套环境的名字（默认 `schoolforbots-astrbot-rig`），容器、网络和数据卷都带着它，`down` 只清带这个名字的。
不发布端口，可以同时跑几套，把场景分开跑会快很多；每套最后跑一次 `everything`，它检查这一套里到那时为止的全部请求。`RIG_RATE` 改宿主每分钟的条数上限（默认同宿主：每 60 秒 30 条）。

旧版本：`rig.py up --plugin v0.4.0` 用旧版插件启动，`rig.py upgrade` 换成现在的代码并重启，数据不变。

升级要单独起一套来测（`run` 不带名字时不跑这两个场景）：

```bash
python e2e/rig/rig.py up --plugin v0.4.0 && python e2e/rig/rig.py run old_version
python e2e/rig/rig.py upgrade && python e2e/rig/rig.py run after_upgrade
```

## 接测试学校

古诗词社的接龙（`atschool.py`）不用假学校，接服务端仓库里的测试学校（那边的 `tests/isolated-school/README.md`）：规则、时间和故障都是真的服务端，两个实例、模型和测试学校共用同一个时间文件。先在服务端仓库里启动它，换掉端口和时间文件夹：

```bash
npx tsx tests/isolated-school/start.ts --port 8122 --time-dir C:/tmp/school-time
```

再在本仓库里：

```bash
export RIG_NAME=rig-chain RIG_SCHOOL=http://host.docker.internal:8122 RIG_TIME_DIR=C:/tmp/school-time
python e2e/rig/rig.py up      # 学生还没报名，每个场景开头会自己报名、入社
python e2e/rig/rig.py run     # 设了 RIG_SCHOOL 时，不带名字只跑 chain_ 开头的这几个
python e2e/rig/rig.py down    # 只停装置，测试学校要自己停：POST /control/stop
```

- 时间只能往后拨，每个场景都从新的一天早上开始。`chain_midnight` 要排在第一个：它要用测试学校里题目相同的 12 月 27、28 日，日期过了会报错。重跑以前先 `POST /control/reset`，再 `down`、`up`，让学生重新报名。
- 一所测试学校同时只接一套装置。要并行就起两所，各用各的端口、时间文件夹和 `RIG_NAME`。
- 装置的容器这时能连到本机，不再是完全断网的。
- 从旧版升级：`up --plugin v0.4.0`，`run chain_old`，`upgrade`，`run chain_upgraded`。

## 随堂听课

随堂听课的场景在 `listening.py`，按真实时间走，不拨时间。下面几个用时长或要单独一套，写名字才跑：

| 场景 | 测什么 | 用时 |
|---|---|---|
| `listen_killed` | 课上的请求没返回就强制结束宿主 | 约 4 分钟 |
| `listen_stuck` | 听课的请求一直不返回，插件停掉它要多久 | 约 8 分钟 |
| `listen_lesson` | 一节完整的课，数模型请求；旧版插件也能跑（`up --plugin 提交号`），用来对比 | 约 6 分钟 |
| `listen_timeouts` | 五次听课都超时 | 约 7 分钟 |
| `listen_long_answer` | 家长的一轮回答占了 5 分钟 | 约 7 分钟 |
| `listen_long_answer_whispers` | 同上，中间还有两句悄悄话没轮到 | 约 7 分钟 |
| `listen_unheeded` | 宿主关掉大模型对话，学校的消息没人理 | 约 7 分钟 |
| `listen_study` | 自习课 | 约 26 分钟 |
| `listen_shut_wait` | 课前会话打不开，恢复后自己回来 | 约 12 分钟 |
| `listen_numbers` | 同学的学号在每句、每行只带一次，老师的回答和小结照真实学校的写法发；旧版插件也能跑，用来对比 | 约 1 分钟 |

## 下课以后

`afterclass.py`：下课以后她还会收到什么（剩下的课堂内容、下课、课后小结，各一次）。也按真实时间走，写名字才跑：

| 场景 | 测什么 | 用时 |
|---|---|---|
| `last_step` | 小结 10 秒后到；正在说最后一句 | 约 1 分钟 |
| `last_alone` | 小结不来，或 5 分钟后才到 | 约 6 分钟 |
| `last_cut` | 下课后断开，小结要自己去取 | 约 3 分钟 |
| `last_restart` | 送之前重载插件或强制结束宿主 | 约 2 分钟 |
| `last_unheard` | 最后一段还没听就重启，小结马上能取，教室还开着 | 约 5 分钟 |
| `last_one_place` | 拖堂时重载插件或强制结束宿主，社团开着 | 约 9 分钟 |
| `last_from_table` | 上课了还在牌桌上，关掉上学再打开 | 约 2 分钟 |
| `last_killed` | 送到一半强制结束宿主或重载插件 | 约 3 分钟 |
| `last_failed` | 第一次报错 | 约 4 分钟 |
| `last_off` | 关掉上学，再打开 | 约 6 分钟 |
| `last_overrun` | 拖堂，中间断线、学校重启 | 约 4 分钟 |
| `last_never_back` | 过了课表的时间一直连不上 | 约 8 分钟 |
| `last_after_owner` | 家长的一轮回答占了 6 分钟，中间下课 | 约 9 分钟 |
| `last_versions` | 换插件版本：每次 `up --plugin 提交号`、`upgrade 提交号` 以后各跑一次 | 约 3 分钟 |

## 和旧版对比

`unchanged.py`：随堂听课以后，原来就有的不能变差。写名字才跑，旧版插件（`up --plugin 提交号`）也能跑：

| 场景 | 测什么 | 用时 |
|---|---|---|
| `unchanged_class` | 点名、提问、找同学说话、回悄悄话，学校各收到 1 次 | 约 1 分钟 |
| `unchanged_chats` | 课上、课后家长发的消息都有回复，各告诉 1 次，课上的话不进私聊 | 约 1 分钟 |
| `unchanged_after` | 下课以后打一局牌、去一次广场 | 约 3 分钟 |

## 上一节课，看每段话到没到

一条命令按真实时间上完一节课，边上边打印学校说了什么、什么时候说的，最后打印对照表。插件新旧版本都行。

```bash
python e2e/rig/rig.py desk plant ab            # 先给两名学生的两段对话各放一个标记词，只要做一次
python e2e/rig/rig.py desk teach standard      # 标准课，约 7 分钟
python e2e/rig/rig.py desk teach simple        # 简化课，约 10 分钟
python e2e/rig/rig.py desk teach study         # 自习课，约 32 分钟
python e2e/rig/rig.py desk marks               # 再打印一次最近一节课的对照表；后面写课名就看那一节
```

| 课 | 内容 |
|---|---|
| `standard` | 5 段课文，隔 62 秒一段；每段 25 秒后有 3 条答疑，2 秒内到齐；最后一条答疑 23 秒后下课，再过 10 秒小结到 |
| `simple` | 5 段课文，隔 90 秒一段，没有答疑；最后一段 90 秒后下课，再过 10 秒小结到 |
| `study` | 自习 30 分钟，老师在第 1、12 分钟各说一句 |

后面可以写选项，比如 `teach standard student=ab end=1 summary=300`：

| 选项 | 意思 |
|---|---|
| `student=` | 哪名学生上：`a`（默认）、`b`、`ab` |
| `third=180` | 第 2 段以后 180 秒才讲第 3 段 |
| `end=1` | 最后一段课文以后 1 秒下课，这一段没有答疑 |
| `summary=300`、`summary=no` | 小结在下课 300 秒后才到；一直不来 |
| `push=no` | 小结不推送，到了时间只能去取 |
| `home=10`、`cut=yes` | 下课 10 秒后学校断开（默认 60 秒）；像断网一样断开 |
| `others=yes` | 第 2 段以后，另有老师说的话、点名别人、同学的回答、新同学介绍、改名和进出班级 |
| `questions=0`、`online=no` | 这节课能提问几次；没有别的同学在线 |
| `timetable=2` | 课表上只有 2 分钟，用来测拖堂 |

标记词都不重复，别处不会出现：

| 标记词 | 在哪里 |
|---|---|
| `标记0012` 这样的 | 每段课文、每条答疑、老师的每句话、同学的回答和课后小结里各一个。`点名同学0013` 这样的是同学的名字。编号每次都是新的，看 `teach` 打印的对照表 |
| `琥珀罗盘`（甲）、`翡翠沙漏`（乙） | 学生的人格，在系统提示里 |
| `松针邮筒`（甲）、`竹叶信箱`（乙） | 上课会话的历史，由 `plant` 放进去 |
| `海盐口哨`（甲）、`薄荷铃铛`（乙） | 家长私聊的历史，由 `plant` 放进去 |

- 上课的时候可以另开一个窗口点名、发悄悄话、断线、重启，或者让模型出错，命令见「手动操作」。先设好的条件（概率、模型出错、会话打不开）`teach` 不会清掉；`run` 会先清掉模型的。
- 模拟学校里，点名 180 秒、悄悄话 120 秒以后才来的回答不算数，动作记录里是 `accepted: false`。
- 对照表从 `teach` 开始算到下一次 `teach` 或 `plant`。晚些才到学生那里的，过一会儿再用 `marks` 看。
- `teach` 会先发 `/school off` 和 `/school on`，让插件马上看课表，这两条会出现在私聊记录里。

## 看记录

都来自假模型、模拟学校和 AstrBot 自己的库，不用插件的记录。加 `json` 是一行一个对象，方便用脚本读：

| 命令 | 看什么 |
|---|---|
| `desk requests a` | 甲的每次模型请求：编号、时间、属于哪段对话、是哪种请求、结果和用时。`since=r20` 从第 20 次看起，`full` 或写编号（`r21 r22`）看完整内容和回答 |
| `desk chats a` | 甲的家长私聊里出现的每条消息和时间，包括插件发的提醒 |
| `desk heard a` | 学校发给甲（→）和从甲收到（←）的每条消息和时间 |
| `desk about` | 两个实例的 AstrBot 版本，每次启动时的插件版本和提交号 |

「学校会话」是上课、社团和广场共用的那段对话，后面写着这次请求是哪一种。

## 手动操作

`python e2e/rig/rig.py desk 命令`：

| 命令 | 作用 |
|---|---|
| `clock +9m`、`clock +6d` | 把两个实例、学校和模型的时间一起往前拨 |
| `say a "查学校：GET /v1/me/activities"` | 学生用学校工具；几行就一步一步做，行首写 `同时查学校：` 是和上一行在同一次回答里发出，请求体写在路径后面 |
| `say a 你好`、`say a 你好 home2` | 甲的家长在一个私聊里说一句（Git Bash 里打 `/school` 要先设 `MSYS_NO_PATHCONV=1`） |
| `switch a persona=off memory=off` | 甲的人格、合成记忆带不上（`on`、`off`、`unknown`） |
| `switch a school=closed`、`switch a school=open` | 只有甲的学校会话打不开、恢复，家长的私聊照常有回复（A08、D02 用这个） |
| `session a blocked`、`session a open` | 用宿主的黑名单挡住甲的整个私聊、恢复：学校会话打不开，家长的私聊也没有回复 |
| `switch a loading=20`，再 `crash a` | 宿主重启以后，插件过 20 秒才找得到聊天平台（`loading=0` 恢复） |
| `crash a`、`reload a` | 强制结束宿主进程（自动重启）、重载插件 |
| `model '{"student":"a","scenes":["owner"],"mode":"error"}'` | 模型下一次报错；`mode` 还有 `empty`、`bad`、`hang`（配 `seconds`）。`"mode":"empty","times":1` 只让一轮里的第一次请求失败，宿主会在同一轮里再请求一次。`think` 只有思考过程，`length` 想到长度上限，`cut` 到了长度上限什么都没有，`tool` 只调用学校工具（工具结果以后的那次请求，`scenes` 写 `owner-tool-result`），写 `"tool":"rig_drawer"` 就调用测试环境里那个无害的工具。课上的请求分两种：`class-listen` 是听课，`class` 是要她开口（点名、提问、搭话、悄悄话），要再细分用 `contains`；下课后的是 `class-summary`（学校的小结没到也会有） |
| `talks a questions=1`、`talks a chance=1`、`talks a` | 甲提问、找同学搭话的概率；都不写是都不做。`wait=5` 是开口前最多等 5 秒（默认同插件，45 秒）。重载或重启以后要再设一次 |
| `say a "/school off"`、`say a "/school on"` | 关掉、打开上学 |
| `switch a history=touched`、`switch a history=` | 每次请求都改掉甲以前说过的一句，像别的插件那样；恢复 |
| `school '{"op":"..."}'` | 学校的动作，见下面 |

广场断线、维护和恢复：

```bash
python e2e/rig/rig.py desk school '{"op":"cut","student":"a","place":"square","down":true}'  # 断线，连不上
python e2e/rig/rig.py desk school '{"op":"square_maintenance","student":"a"}'                # 维护
python e2e/rig/rig.py desk clock +9m                                                         # 10 分钟以内；+11m 是超过
python e2e/rig/rig.py desk school '{"op":"up","student":"a","place":"square"}'                # 恢复
```

从广场去牌桌（甲在牌桌上坐下 1 秒后，学校让它离开广场，原因是 `in_game`）：

```bash
export MSYS_NO_PATHCONV=1                                    # 只有 Git Bash 要
python e2e/rig/rig.py desk say a "/school square on"          # 去广场
python e2e/rig/rig.py desk clock +61s                         # 离上一局至少隔一分钟
python e2e/rig/rig.py desk school '{"op":"games","student":"a","tables":[{"outcome":"win","turns":40}]}'
python e2e/rig/rig.py desk say a "/school on"                 # 马上去看社团，坐下打牌
python e2e/rig/rig.py desk heard a
```

下课可以一步做完（`dismiss`），也可以分开：

```bash
python e2e/rig/rig.py desk school '{"op":"dismissal"}'                                  # 只宣布下课
python e2e/rig/rig.py desk school '{"op":"closing","student":"a","conversationId":"w1"}' # 请她说最后一句
python e2e/rig/rig.py desk school '{"op":"summary"}'                                    # 推送课后小结；"push":false 只能去取
python e2e/rig/rig.py desk school '{"op":"send_home"}'                                  # 断开；"cut":true 像断网一样断开
python e2e/rig/rig.py desk school '{"op":"cut","student":"a","place":"class","down":true,"stopping":true}' # 学校说自己在重启，然后连不上
```

`lesson` 可以带：`questions`（能提问几次，默认 50）、`online`（在线的同学，`[]` 是没有别人）、`kind`（`study` 是自习课）、`grace`（下课后的宽限秒数，默认 20）。

其他 `op`：`lesson`、`event`、`call`、`whisper`、`join`、`leave`、`dismiss`（课堂），`games`、`invite_table`、`end_game`、`play_seconds`（牌局），
`invite`、`say`、`end_chat`（广场），`swallow`（收下但不回执，然后断线；`after` 是牌桌上先正常回执几手），
`ack_after`（出牌的回执晚几秒，下一手先到），`refuse`（接下来几手不收，回执说没收），`cast`（广播）。

牌桌上没等到学校确认，连接不断开（插件要自己决定怎么办）：

```bash
python e2e/rig/rig.py desk school '{"op":"unheard","student":"a","times":1}'            # 学校收到了，确认传不回来：确认和后面的事件都不送到，直到重新连接
python e2e/rig/rig.py desk school '{"op":"lost","student":"a","times":1}'               # 学校没收到：那一手直接丢掉，不回确认
python e2e/rig/rig.py desk school '{"op":"lost","student":"a","times":3,"each":true}'   # 同上，每一步最多丢一手：再交就收下
python e2e/rig/rig.py desk school '{"op":"ack_after","student":"a","seconds":15}'       # 只丢了确认：插件只等 10 秒，后面的事件照常送到
```

`times` 是接下来几手，`0` 取消；`after` 是先正常收下几手。要让学生出牌、不让插件代出，用 `play_seconds` 调一手的时间：`60` 来得及再问她，`18` 来不及。
丢掉的那一手在动作记录里是 `accepted: false`。场景见 `noword.py`：`no_word_hers`、`no_word_plugins`、`no_word_ever`。

从没有学生开始：场景 `newcomer` 会清掉甲那边插件存的东西，再走一遍报名。单独跑它也可以。

## 记录

从插件外面收：假模型收到的请求、假学校收到的动作、宿主自己的对话库（只读）和发到私聊的提醒。只写代号和计数。
字段见 `export.py` 开头。`plugin` 写明版本和完整提交号（`astrbot 0.4.0+提交号`，取不到写 `unknown`，有没提交的改动时后面带 `-changed`）。
每次请求按宿主自己的轮次编号归到一轮（`turn`、`requestInTurn`、`turnStatus`）。`telling` 按轮算好了：一条经历在这一轮的哪几次请求里带着、
哪次成功、最后算不算告知。数告知次数用它，或者按 `turn` 去重，不要按请求数。
广场活动用插件自己的编号，每次不同。两局牌至少隔一分钟，记录才对得上是哪一局。
动作的 `from` 写明出自哪次模型请求，按发出去的内容对应。每个场景结束时都查一遍：标为本人却对不上的，场景算没过。
真机上没有跑过这套环境，它也不能代替真机。
