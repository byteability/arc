"""curses drawing and the key loop of arc tui."""

import curses
import sys
from collections.abc import Callable

from arc import cli, history
from arc.archiver import Canceled
from arc.config import Config
from arc.progress import Progress
from arc.tui import actions
from arc.tui.forms import (CANCEL, CTRL_C, ENTER_KEYS, ESC, KEY_DOWN, KEY_END, KEY_HOME, KEY_NPAGE, KEY_PPAGE,
                           KEY_RESIZE, KEY_UP, SUBMIT, Form, Key, Row, TextField)

NARROW = 60
LIST_HELP = "↑↓ move  / filter  a add  r/Enter restore  q quit"
FILTER_HELP = "type to filter  Enter done  Esc clear"
FORM_HELP = "Tab/↑↓ move  Space toggle  ←→ choose  Enter next/OK  Ctrl+S submit  Esc cancel"


def cut(text: str, width: int) -> str:
    if width <= 0:
        return ""
    return text if len(text) <= width else text[:width - 1] + "…"


class App:
    def __init__(self, stdscr: "curses.window", cfg: Config):
        self.scr = stdscr
        self.cfg = cfg
        self.records: list[dict] = []
        self.details: dict[str, list[str]] = {}  # details lines by archive id, cleared on load
        self.filter = TextField("filter", "Filter")
        self.filtering = False
        self.selected = 0
        self.top = 0
        self.styles = {"normal": curses.A_NORMAL, "focus": curses.A_REVERSE, "dim": curses.A_DIM,
                       "error": curses.A_BOLD, "title": curses.A_BOLD}
        curses.raw()  # Ctrl+S reaches the form, Ctrl+C comes as a key (see key())
        self.scr.keypad(True)
        self.load()

    # data

    def load(self, select_id: str | None = None) -> None:
        current = select_id or (self.shown()[self.selected]["id"] if self.shown() else None)
        self.records = history.archives(self.cfg.archive_dir)
        self.details = {}
        shown = self.shown()
        if select_id and not any(r["id"] == select_id for r in shown):
            self.filter = TextField("filter", "Filter")
            shown = self.shown()
        ids = [r["id"] for r in shown]
        self.selected = ids.index(current) if current in ids else min(self.selected, max(0, len(ids) - 1))

    def shown(self) -> list[dict]:
        term = self.filter.text
        return [r for r in self.records if history.matches(r, term)] if term else self.records

    # drawing

    def put(self, y: int, x: int, text: str, style: str = "normal", width: int | None = None) -> None:
        h, w = self.scr.getmaxyx()
        if y < 0 or y >= h or x >= w:
            return
        width = w - x if width is None else min(width, w - x)
        try:
            self.scr.addstr(y, x, cut(text, width), self.styles[style])
        except curses.error:
            pass  # writing the bottom-right cell raises after the write

    def put_row(self, y: int, x: int, row: Row, width: int) -> None:
        for text, style in row:
            self.put(y, x, text, style, width)
            width -= len(text)
            x += len(text)
            if width <= 0:
                return

    def key(self) -> Key:
        k = self.scr.get_wch()
        if k == CTRL_C:
            raise KeyboardInterrupt
        return k

    def draw_list(self) -> None:
        self.scr.erase()
        h, w = self.scr.getmaxyx()
        self.put(0, 0, f"arc tui  {self.cfg.archive_dir}", "title")
        text, col = self.filter.window(max(1, w - 9))
        self.put(1, 0, "Filter: ", "normal")
        self.put(1, 8, text or ("" if self.filtering else "(press / to filter)"), "normal" if text else "dim")
        body_top, body_bottom = 2, h - 1
        if w >= NARROW:
            list_w = w * 3 // 5
            list_box = (body_top, 0, body_bottom - body_top, list_w)
            detail_box = (body_top, list_w + 1, body_bottom - body_top, w - list_w - 1)
            for y in range(body_top, body_bottom):
                self.put(y, list_w, "│", "dim")
        else:
            list_h = max(1, (body_bottom - body_top) // 2)
            list_box = (body_top, 0, list_h, w)
            self.put(body_top + list_h, 0, "─" * w, "dim")
            detail_box = (body_top + list_h + 1, 0, body_bottom - body_top - list_h - 1, w)
        shown = self.shown()
        y0, x0, lh, lw = list_box
        if not shown:
            self.put(y0, x0, "(no archives)" if not self.filter.text else "(no match)", "dim", lw)
        self.selected = max(0, min(self.selected, len(shown) - 1))
        if self.selected < self.top:
            self.top = self.selected
        elif self.selected >= self.top + lh:
            self.top = self.selected - lh + 1
        for i, r in enumerate(shown[self.top:self.top + lh]):
            style = "focus" if self.top + i == self.selected else "normal"
            self.put(y0 + i, x0, f"{cli.format_row(r):<{lw}}", style, lw)
        y0, x0, dh, dw = detail_box
        if shown and dh > 0:
            record = shown[self.selected]
            if record["id"] not in self.details:
                self.details[record["id"]] = actions.details(self.cfg.archive_dir, record)
            for i, line in enumerate(self.details[record["id"]][:dh]):
                self.put(y0 + i, x0, line, "normal", dw)
        self.put(h - 1, 0, FILTER_HELP if self.filtering else LIST_HELP, "dim")
        if self.filtering:
            curses.curs_set(1)
            self.scr.move(1, min(w - 1, 8 + col))
        else:
            curses.curs_set(0)
        self.scr.refresh()

    def draw_form(self, form: Form) -> None:
        self.scr.erase()
        h, w = self.scr.getmaxyx()
        self.put(0, 0, form.title, "title")
        rows, cursor, focus_row = form.render(max(10, w - 4))
        space = max(1, h - 3)
        top = max(0, min(focus_row - space + 1, len(rows) - space)) if focus_row >= space else 0
        for i, row in enumerate(rows[top:top + space]):
            self.put_row(2 + i, 2, row, w - 2)
        self.put(h - 1, 0, FORM_HELP, "dim")
        if cursor and top <= cursor[0] < top + space and 2 + cursor[1] < w:
            curses.curs_set(1)
            self.scr.move(2 + cursor[0] - top, 2 + cursor[1])
        else:
            curses.curs_set(0)
        self.scr.refresh()

    def message(self, text: str) -> None:
        h, _ = self.scr.getmaxyx()
        self.put(h - 1, 0, f"{text:<200}", "title")
        self.scr.refresh()

    # loops

    def loop(self) -> None:
        while True:
            self.draw_list()
            k = self.key()
            if k == KEY_RESIZE:
                continue
            if self.filtering:
                self.filter_key(k)
            elif k in ("q", "Q"):
                return
            elif k == "/":
                self.filtering = True
            elif k in ("a", "A"):
                self.add()
            elif (k in ("r", "R") or k in ENTER_KEYS) and self.shown():
                self.restore(self.shown()[self.selected])
            else:
                self.move_key(k)

    def filter_key(self, k: Key) -> None:
        if k == ESC:
            self.filter = TextField("filter", "Filter")
            self.filtering = False
        elif k in ENTER_KEYS:
            self.filtering = False
        elif k in (KEY_UP, KEY_DOWN, KEY_PPAGE, KEY_NPAGE):
            self.move_key(k)
        elif self.filter.handle(k):
            self.selected = 0

    def move_key(self, k: Key) -> None:
        page = max(1, self.scr.getmaxyx()[0] - 4)
        steps = {KEY_UP: -1, KEY_DOWN: 1, KEY_PPAGE: -page, KEY_NPAGE: page, KEY_HOME: -10 ** 9, KEY_END: 10 ** 9}
        if k in steps:
            self.selected = max(0, min(len(self.shown()) - 1, self.selected + steps[k]))

    def form(self, form: Form) -> bool:
        """Show the form until it is submitted (True) or closed (False)."""
        while True:
            self.draw_form(form)
            k = self.key()
            if k == KEY_RESIZE:
                continue
            result = form.handle_key(k)
            if result in (SUBMIT, CANCEL):
                curses.curs_set(0)
                return result == SUBMIT

    def add(self) -> None:
        step1 = actions.add_folder_form(self.cfg)
        while True:
            if not self.form(step1):
                return
            self.message("checking the folder for a bender project and a GitHub repo…")
            try:
                step2 = actions.add_form(self.cfg, str(step1.values()["folder"]))
                break
            except cli.ERRORS as e:
                step1.errors = {"folder": str(e)}
        if self.form(step2):
            rec = self.operation(actions.command_line(step2), lambda p: actions.run_add(self.cfg, step2, p))
            self.load(select_id=rec["id"] if rec else None)

    def restore(self, record: dict) -> None:
        form = actions.restore_form(self.cfg, record)
        if self.form(form):
            self.operation(actions.command_line(form), lambda p: actions.run_restore(self.cfg, form, p))
            self.load(select_id=record["id"])

    def operation(self, header: str, step: Callable[[Progress], object]) -> object:
        """Run step outside curses so its progress and output look as in the CLI, then wait for Enter."""
        curses.def_prog_mode()
        curses.endwin()
        print(f"\n$ {header}", flush=True)
        progress = Progress()
        result = None
        try:
            result = step(progress)
        except (*cli.ERRORS, Canceled, KeyboardInterrupt) as e:
            cli.report(e, progress)
        sys.stdout.flush()
        print("\nPress Enter to return to arc tui ", end="", file=sys.stderr, flush=True)
        try:
            sys.stdin.readline()
        except KeyboardInterrupt:
            print(file=sys.stderr)
        curses.reset_prog_mode()
        self.scr.clear()
        return result
