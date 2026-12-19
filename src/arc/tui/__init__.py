"""arc tui: browse, add and restore archives in a curses terminal UI. curses is imported only when it runs."""

import os

from arc.config import Config


class TuiError(Exception):
    pass


def run(cfg: Config) -> None:
    try:
        import curses
    except ImportError:
        raise TuiError("arc tui needs the curses module (not available on this platform)") from None
    from arc.tui.screens import App

    os.environ.setdefault("ESCDELAY", "25")  # Esc closes a form without the default 1 s wait
    curses.wrapper(lambda stdscr: App(stdscr, cfg).loop())
