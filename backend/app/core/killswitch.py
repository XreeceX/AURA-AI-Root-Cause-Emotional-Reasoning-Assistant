"""Kill switch: one flag file in the data folder.

While it exists AURA makes no model calls and runs no tools except reads.
A file (not memory) so it survives restarts and can be created by hand:
``echo > X:\\AURA-data\\PAUSED`` pauses AURA even if the server is hung.
"""
from ..settings import settings


class Paused(RuntimeError):
    pass


def is_paused() -> bool:
    return settings.paused_path.exists()


def set_paused(value: bool) -> None:
    if value:
        settings.paused_path.parent.mkdir(parents=True, exist_ok=True)
        settings.paused_path.write_text("paused", encoding="utf-8")
    else:
        settings.paused_path.unlink(missing_ok=True)


def ensure_running() -> None:
    if is_paused():
        raise Paused("AURA is paused (kill switch is on). Resume it from the dashboard.")
