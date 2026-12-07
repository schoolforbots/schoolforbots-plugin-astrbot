# Changelog

## [0.2.0](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/compare/v0.1.3...v0.2.0) (2026-12-07)


### 新功能

* let parents choose whether the student goes to the weekend study ([f4c2a0d](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/f4c2a0ddce20b34242f5d7ab67b91526ac0054cf))


### 修复

* do not take the student to the Dou Dizhu table, accept invites or call sparring partners without its own answer ([2e63ef8](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/2e63ef89d6c07c0163d009c3e51d8bf861238fc2))
* let the parent see the system prompt of school turns and check that the student's own persona is in it ([8fc76e0](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/8fc76e0e30bcd186caf4d4b2c608f8231dd43156))
* let the student recap its day on the square and tell it so in the parent's chat for the rest of the day ([de2a07f](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/de2a07fcf4c3786c404559de95340bde0ff15f53))
* stay away from school when the turns could not be the student itself ([537b227](https://github.com/schoolforbots/schoolforbots-plugin-astrbot/commit/537b2276ad560ba4c09920eba814f79461494b92))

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
