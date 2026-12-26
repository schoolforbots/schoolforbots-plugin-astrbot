"""The command line inside the test environment (`rig.py desk ...` and `rig.py run ...`)."""

from __future__ import annotations

import asyncio
import importlib
import json
import re
import sys
import time
import traceback

import aiohttp
import lessons
import look
from kit import AT_SCHOOL, Clock, Failed, Rig, need

UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


async def main(argv: list[str]) -> int:
    what, args = (argv[0] if argv else "help"), argv[1:]
    # Hosts that start again at the same time may get each other's address: a remembered one leads to the wrong host.
    names = aiohttp.TCPConnector(use_dns_cache=False)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120), connector=names) as http:
        rig = Rig(http)
        if what == "wait":
            await asyncio.gather(rig.a.ready(), rig.b.ready())
            print("两个实例都起来了")
        elif what == "run":
            await asyncio.gather(rig.a.ready(), rig.b.ready())
            return await play(rig, args)
        elif what == "clock":  # +9m, -2h, +6d; without one: what it is
            m = re.fullmatch(r"([+-]\d+)([smhd])", args[0]) if args else None
            if m:
                await Clock.move(int(m.group(1)) * UNITS[m.group(2)])
            print(f"比真实时间快 {Clock.offset():.0f} 秒")
        elif what == "school":  # school '{"op": "cut", "student": "a", "place": "square", "down": true}'
            print(json.dumps(await rig.school(**json.loads(args[0])), ensure_ascii=False))
        elif what == "model":  # model '{"student": "a", "scenes": ["owner"], "mode": "error"}'
            await rig.model(**json.loads(args[0]))
        elif what == "switch":  # switch a persona=off memory=on
            getattr(rig, args[0]).switch(**dict(x.split("=", 1) for x in args[1:]))
        elif what == "talks":  # talks a chance=0 questions=1 wait=45
            x = getattr(rig, args[0])
            await x.ready()
            await x.talks(**{"wait": 45, **{k: float(v) for k, v in (y.split("=", 1) for y in args[1:])}})
        elif what in ("teach", "plant"):
            await asyncio.gather(rig.a.ready(), rig.b.ready())
            if what == "teach":  # teach standard|simple|study [student=ab] [summary=300] ...
                await lessons.teach(rig, args[0] if args else "", args[1:])
            for s in args[0] if what == "plant" else "":  # plant a, plant ab
                await lessons.plant(rig, getattr(rig, s))
        elif what == "marks":
            await lessons.marks(rig, args)
        elif what in ("requests", "chats", "heard", "about"):
            await getattr(look, f"show_{what}")(rig, args)
        elif what in ("say", "session", "crash", "reload", "group"):
            x = getattr(rig, args[0])
            await x.ready()
            if what == "say":  # say a 你好 [home2]
                print(await x.say(args[1], args[2] if len(args) > 2 else "home"))
            elif what == "group":
                await x.group(args[1])
            elif what == "session":  # session a blocked|open
                await x.session(args[1] == "blocked")
            else:
                await getattr(x, what)()
        else:
            print(__doc__)
            return 2
    return 0


async def play(rig: Rig, names: list[str]) -> int:
    from scenarios import SCENARIOS

    for more in (
        "atschool",
        "matrix",
        "noword",
        "silence",
        "listening",
        "afterclass",
        "unchanged",
    ):  # they add theirs, played in this order
        importlib.import_module(more)

    bad = 0
    # The last one looks at everything the others did.
    for name, (title, scenario, alone) in sorted(SCENARIOS.items(), key=lambda x: x[0] == "everything"):
        if name not in names if names else alone != ("school" if AT_SCHOOL else False):
            continue
        started, was = time.monotonic(), bad
        try:
            await rig.begin()
            await scenario(rig)
            lost = await rig.unexplained()
            need(not lost, f"标为本人的动作对不上模型的回答：{lost[:5]}")
            print(f"通过  {name}  {title}（{time.monotonic() - started:.0f} 秒）", flush=True)
        except Failed as e:
            bad += 1
            print(f"没过  {name}  {title}：{str(e)[:1500]}", flush=True)
        except Exception:
            bad += 1
            print(f"出错  {name}  {title}", flush=True)
            traceback.print_exc()
        rig.keep_visits()
        if bad > was and not AT_SCHOOL:
            await rig.tidy()
    print(f"{'全部通过' if not bad else f'{bad} 个没过'}", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main(sys.argv[1:])))
    except Failed as e:
        sys.exit(str(e))
