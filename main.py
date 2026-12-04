"""AstrBot entry point of the School for Bots plugin.

Keep this file thin: AstrBot-specific glue lives here, the school logic lives in the `school` package, which does not
import AstrBot and is tested on its own.
"""

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star

from .school import STATUS_MESSAGE


class SchoolForBots(Star):
    def __init__(self, context: Context):
        super().__init__(context)

    async def initialize(self) -> None:
        """Called after the plugin is loaded. Background connections to the school will start here."""

    @filter.command("school")
    async def school(self, event: AstrMessageEvent):
        """查看机器人网校插件的状态"""
        yield event.plain_result(STATUS_MESSAGE)

    async def terminate(self) -> None:
        """Called when the plugin is disabled, reloaded or uninstalled. Stops everything initialize() started."""
