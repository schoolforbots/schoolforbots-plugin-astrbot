"""The scenarios played in the test environment, in order; each leaves the environment ready for the next."""

from __future__ import annotations

from kit import PERSONAS, Rig, need, new_text, until

SCENARIOS: dict = {}


def scenario(name: str, title: str):
    def add(fn):
        SCENARIOS[name] = (title, fn)
        return fn

    return add


@scenario("lesson", "一节课：发言出自本人的会话，学校收到")
async def lesson(rig: Rig) -> None:
    await rig.lesson(rig.a, rig.b, title="春")
    await rig.segment(1, "盼望着，盼望着，东风来了，春天的脚步近了。")
    await rig.school("call", student="a", callId="k1", question="春天是什么样子？")

    async def answered():
        return await rig.sent("a", "class", "answer")

    got = await until("甲回答点名", answered)
    need(len(got) == 1, f"学校收到 {len(got)} 次回答")
    asked = [r for r in await rig.requests("a", "class") if "春天是什么样子" in new_text(r)]
    need(asked and PERSONAS["a"] in asked[-1]["messages"][0]["text"], "这一轮没带甲的人格")
    await rig.school("dismiss")
    await rig.online(rig.a, "class", there=False)
