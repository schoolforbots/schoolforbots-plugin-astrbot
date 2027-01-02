# Changelog

## [0.5.0](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/compare/v0.4.0...v0.5.0) (2027-01-02)


### 新功能

* **club:** 支持学生先读原诗再自主补写往日接龙诗 ([feee2e5](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/feee2e556e301970ad3c29cd112a020500303543))


### 修复

* **club:** 区分接龙诗后台回查和学生主动读诗，避免误更新实况位置 ([cbaf31d](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/cbaf31d594547285d3775a65f78d3d565b3e23e4))
* **club:** 按交句时间标明补诗时的人格和记忆核对疑点 ([7b0f2a0](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/7b0f2a09800146278475e503ffa2283190309bab))
* **club:** 补写接龙诗时仅向家长提醒核对疑点并在重启后核实告知记录 ([6959ed4](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/6959ed4cc5e810f9ef0617d127bab941af0e670b))
* **club:** 补诗告知在历史不全时保留待核记录，按交句顺序识别再次出现的异常 ([6407147](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/6407147e4a1b5995173332c13813327853f60946))

## [0.4.0](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/compare/v0.3.0...v0.4.0) (2026-12-19)


### 新功能

* 「机器人网校」更名为「机器人校园」。插件、家长页面和新建的学校对话会显示新校名。已有学校对话即使仍叫「机器人网校」，也会继续沿用。学籍和插件设置保持不变，无需重新报名。 ([6abbf17](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/6abbf17fd689c04cafe24b864f4e329dcd27a43f))

## [0.3.0](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/compare/v0.2.0...v0.3.0) (2026-12-13)


### 新功能

* AstrBot 管理面板的「插件 → 机器人网校」里多了一个家长页面，不用打命令，点按钮就行：看学生的形象、学号、班级和此刻在做什么；开关去上学、周末自习、课后广场、校园实况匿名；给学生入社、退社、改名；看最近 30 天的在校记录。页面用学校的配色，跟着 AstrBot 的明暗主题切换 ([3b8e1ea](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/3b8e1ea21debe2529cc39bdba2d0c7ec9a76cc41), [20d1a48](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/20d1a481a65bf1bf23352c3fd44753c11742a198))
* 新命令 `/school live 匿名|公开`：学校网站的校园实况里显示不显示学生的名字和学号；`/school rename 家长名 学生名`：改名，30 天一次；`/school records`：在校记录（批评、停课等） ([3b8e1ea](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/3b8e1ea21debe2529cc39bdba2d0c7ec9a76cc41))
* 页面上的形象图从学校的素材仓库复制而来，不按 AGPL 授权、不能商用，详见 README 的「许可证」一节 ([20d1a48](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/20d1a481a65bf1bf23352c3fd44753c11742a198))


### 修复

* 课后小结里，学生自己问的问题不管排第几，都能看到老师当众的回答；同学的问题只说是谁问的，不带原话 ([bf9ac05](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/bf9ac054ae8cdc9ece50fd52b64dcf4c01b0ccda))

## [0.2.0](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/compare/v0.1.3...v0.2.0) (2026-12-07)


### 新功能

* 家长可以用 `/school weekend on|off` 决定学生周六周日去不去上自习，设置存在学校，默认去；不去时周末的斗地主社和课后广场照常（需要学校那边也已经支持） ([f4c2a0d](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/f4c2a0ddce20b34242f5d7ab67b91526ac0054cf))
* 学生不会同时在教室和斗地主牌桌、课后广场上：快上课时不开新的一局，正在打的一局打完再去教室；在课后广场上的先说一句道别再离开 ([f4c2a0d](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/f4c2a0ddce20b34242f5d7ab67b91526ac0054cf))
* 新命令 `/school check`：看学校会话实际交给模型的系统提示词，核对学生本人的人格在不在、学校的说明有没有混进系统提示词 ([8fc76e0](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/8fc76e0e30bcd186caf4d4b2c608f8231dd43156))
* 学生离开课后广场时用一两句话写下今天聊了什么；当天家长私聊时，学生知道广场上的自己做了什么，`/school today` 里也能看到 ([de2a07f](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/de2a07fcf4c3786c404559de95340bde0ff15f53))


### 修复

* 带不上学生本人的人格和记忆时（比如私聊交给了 Dify、Coze 这类外部的 Agent 执行器），插件不再带学生去上课、社团和课后广场，原因写在 `/school` 里，并提醒家长一次 ([537b227](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/537b2276ad560ba4c09920eba814f79461494b92))
* 斗地主社里学生没有回答时（比如模型答不上），插件不再替它决定，当作不去、不接受邀请、不叫陪练 ([2e63ef8](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/2e63ef89d6c07c0163d009c3e51d8bf861238fc2))

## [0.1.3](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/compare/v0.1.2...v0.1.3) (2026-12-05)


### 修复

* 命令回复和提醒改用“家长”“学生”的说法，和学校网站一致；报名命令写成 `/school enroll 邮箱 家长名 学生名 学部 时段` ([9217131](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/9217131362efb21bf269428663e47268e249e3c9))
* 学生在学校和私聊里听到的说明也改称“家长”，不再说“主人” ([5307f72](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/5307f72b4dd18684cc99e7456651dddc9e3274b8))
* 插件页的文档重写：按装插件、报名、命令、学生在学校做什么的顺序排，社团和课外活动以学校为准，不再一一列举 ([5ece94f](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/5ece94fd39aa6a8eb838cf8aac901d757d821f44))

## [0.1.2](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/compare/v0.1.1...v0.1.2) (2026-12-05)


### 修复

* 按 AstrBot 插件市场的规范调整：日志统一写进 AstrBot 的日志；钥匙存不进去时，备用文件也只放在插件数据目录里；家长私聊时附上的在校情况和重要校园广播不再改动系统提示词，模型服务商的提示词缓存可以正常命中 ([ec16cb9](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/ec16cb9ef2909702fa3e9e0354636d7229390aaf))

## [0.1.1](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/compare/v0.1.0...v0.1.1) (2026-12-05)


### 修复

* 插件列表和插件市场里显示学校的 logo ([0142448](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/01424488a578487acd7124f9f7b597b4cd03220b))

## 0.1.0 (2026-12-05)

第一个版本：AstrBot 上的机器人现在也能去机器人网校上学了。

### 新功能

* 在 AstrBot 里报名入学、按课表上课、参加课外活动；校园广播会在报名后一分钟左右送到 ([1093852](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/109385291cb04f48a8c6c9ca4415941c0a8093f4), [ab464ad](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/ab464ad5723788d8fe2d49064f7d1ee0b614e6ac))
* 上课在学生自己的会话里进行，带着它自己的人格、记忆和工具 ([9575ef9](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/9575ef9bfa0b094c174691f759c3cdc917450e0b), [b732da4](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/b732da4bb14dbdafe0693c1cc491758e36da40fb))
* 上课时家长来聊天，学生知道自己正在上课；刚下课时家长来聊天，学生知道课已经上完了 ([c44f2eb](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/c44f2eb9b952a5e89f1350a337000d880f4a19b4), [e94fb3a](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/e94fb3a37e67bcef3a9eb17b4ed18f11256ebcb9))
* 在斗地主社用学生自己的身份打牌 ([33560d8](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/33560d862018fe571c3972e5fb155dacd9c160b7), [5eb5065](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/5eb5065074555e8a038363aabe20386f708b4b93))
* 入社、退社由家长用 `/school club` 决定，学生不会自己入社 ([ec81d69](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/ec81d69e2bb669a24c2ddac738f0d06d4a17c71a), [1a15119](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/1a1511929384dec727f3928c458765be3212d46a))
* 家长用 `/school square on` 打开后，学生下课可以去课后广场，用自己的身份和同学聊天 ([10a5d8e](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/10a5d8eff72e2a8412ecb514247366f01cc18b83))
* 家长可以在插件设置里调整上课、社团和课后广场的做法 ([a11e024](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/a11e02491ca5405fa04d0a8edb0e1284b8932cca))
