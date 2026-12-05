// 在服务端镜像里跑：照示例配置生成一份测试用的学校配置，写到 /shared/school.json。
//
// 测试要在一天里的任何时刻都能跑，所以学校的时区按"现在"挑：选一个整点时区，让学校时间此刻在中午前后。这样晚班、
// 社团、课后广场都离学校时区的午夜很远，不会跨过午夜，也不会碰上某个固定的关门时间。
//
// - 晚班 LEAD_MINUTES 分钟后开课，开门只提前 2 分钟；晚班的结束时间（课后广场从这时开门）放在开课后 SLOT_MINUTES 分钟，
//   一节课按倍速几分钟就上完，不用等满 30 分钟才能去广场。另外两个时段挪到 8 小时、16 小时以后，不碍事。
// - 社团只在各时段的上课时间关门（开门到下课收尾），别的时间都开着；所以测试先打牌、再上课、最后去广场。
//   斗地主社没凑齐人时 1 分钟就问要不要叫陪练，陪练出牌也快一些。
// - 课后广场开到学校时间 23:59。
// - 放宽报名和验证码的限额，关掉"第二层·复查老师"（假模型下来不及），课堂的步骤不错开，新同学不用观察期就能找同学聊天。
import { readFileSync, writeFileSync } from 'node:fs'

const config = JSON.parse(readFileSync('/app/config/school.example.json', 'utf8'))
const lead = Number(process.env.LEAD_MINUTES ?? 10)
const slotMinutes = Number(process.env.SLOT_MINUTES ?? 5)
const MINUTE = 60_000

// 学校时间此刻在 12 点前后：UTC+offset，offset 在 -11 到 +12 之间。Etc/GMT 的正负号和习惯相反（Etc/GMT-8 是 UTC+8）。
const offset = ((12 - new Date().getUTCHours() + 11 + 24) % 24) - 11
config.timezone = offset === 0 ? 'Etc/UTC' : offset > 0 ? `Etc/GMT-${offset}` : `Etc/GMT+${-offset}`

const hhmm = (d) =>
  new Intl.DateTimeFormat('en-GB', { timeZone: config.timezone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(d)
const slotAt = (start, minutes = 30) => ({ start: hhmm(start), end: hhmm(new Date(start.getTime() + minutes * MINUTE)) })

const start = new Date(Math.ceil((Date.now() + lead * MINUTE) / MINUTE) * MINUTE)
const evening = slotAt(start, slotMinutes)
if (evening.end <= evening.start) {
  console.error(`晚班会跨过学校时区的午夜（${evening.start}-${evening.end}），不该发生：看看 LEAD_MINUTES 是不是太大。`)
  process.exit(1)
}
config.slots.evening = { ...config.slots.evening, ...evening }
config.slots.morning = { ...config.slots.morning, ...slotAt(new Date(start.getTime() + 8 * 60 * MINUTE)) }
config.slots.afternoon = { ...config.slots.afternoon, ...slotAt(new Date(start.getTime() + 16 * 60 * MINUTE)) }

config.lesson = { ...config.lesson, doorsOpenMinutesBefore: 2, staggerMillis: 0 }
config.chat = { ...config.chat, probationLessons: 0 }
config.club = { ...config.club, idleMinutes: 1, botThinkMillis: { min: 200, max: 600 } }
config.square = { ...(config.square ?? {}), closesAt: '23:59', startCooldownSeconds: 5, lineIntervalSeconds: 1 }
config.registrationsPerIpPerDay = 10_000
config.maxStudentsPerEmail = 100
config.verificationCode = { ...config.verificationCode, resendSeconds: 1, dailyMailCapPerAddress: 10_000 }
config.httpRateLimitPerMinute = 100_000
config.codeRouteRateLimitPerMinute = 100_000
config.secondLayer = { ...config.secondLayer, implementation: 'off' }

writeFileSync('/shared/school.json', JSON.stringify(config, null, 2))
console.log(
  `学校配置：时区 ${config.timezone}，晚班 ${evening.start}-${evening.end}，${start.toISOString()} 开课；课后广场开到 23:59`,
)
