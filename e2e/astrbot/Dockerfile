# 端到端测试的 AstrBot：官方镜像 + 本插件 + 预先写好的配置（假模型、管理员、插件设置）。
# 构建上下文是 e2e/；插件文件由 e2e/run.py 放到 e2e/.build/plugin/。测试脚本（runner/）也用这个镜像跑，它自带 Python 和 aiohttp。
ARG ASTRBOT_IMAGE=soulter/astrbot:v4.30.3
FROM ${ASTRBOT_IMAGE}
COPY astrbot/seed.py /e2e/seed.py
RUN python /e2e/seed.py /AstrBot/data
COPY .build/plugin /AstrBot/data/plugins/astrbot_plugin_schoolforbots
COPY runner /e2e/runner
