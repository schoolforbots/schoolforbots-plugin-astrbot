"""The plugin's logger. AstrBot plugins log only through `astrbot.api.logger`, but this package must not import AstrBot:
main.py hands that logger in with `use()`, and every module here logs through `log`. Until then (in tests) nothing is
logged, unless a test hands in its own logger."""

from typing import Any


class _Silent:
    def __getattr__(self, name: str) -> Any:
        return lambda *args, **kwargs: None


_target: Any = _Silent()


def use(logger: Any) -> None:
    """Log through `logger` (AstrBot's) from now on; None goes back to logging nothing."""
    global _target
    _target = logger if logger is not None else _Silent()


class _Log:
    def __getattr__(self, name: str) -> Any:
        return getattr(_target, name)


log: Any = _Log()
