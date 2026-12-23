# The test environment's one image: the official AstrBot with a clock that can be moved. The school, the model and the
# scenarios run in it too (it has Python and aiohttp).
ARG ASTRBOT_IMAGE=soulter/astrbot:v4.30.3
FROM ${ASTRBOT_IMAGE}
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends libfaketime >/dev/null && rm -rf /var/lib/apt/lists/* \
 && ln -s "$(find /usr/lib -name libfaketime.so.1 | head -1)" /usr/local/lib/libfaketime.so
