"""Form model for arc tui: fields, focus, key handling, validation and rendering to text rows, without curses.

Keys are what curses get_wch() returns: a one-character str, or an int key code (the ncurses values below).
"""

from collections.abc import Callable
from dataclasses import dataclass, field

KEY_DOWN, KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_HOME, KEY_BACKSPACE = 258, 259, 260, 261, 262, 263
KEY_DC, KEY_NPAGE, KEY_PPAGE, KEY_ENTER, KEY_BTAB, KEY_END, KEY_RESIZE = 330, 338, 339, 343, 353, 360, 410

ESC, TAB, CTRL_C, CTRL_S = "\x1b", "\t", "\x03", "\x13"
ENTER_KEYS = ("\n", "\r", KEY_ENTER)
BACKSPACE_KEYS = ("\x7f", "\b", KEY_BACKSPACE)

SUBMIT, CANCEL = "submit", "cancel"

Key = str | int
Values = dict[str, object]


def printable(key: Key) -> bool:
    return isinstance(key, str) and len(key) == 1 and key.isprintable()


@dataclass
class Field:
    key: str
    label: str
    enabled_if: Callable[[Values], bool] | None = None
    focusable = True

    def value(self) -> object:
        return None

    def handle(self, key: Key) -> bool:
        """Handle a key; return True when it was used."""
        return False


@dataclass
class Label(Field):
    """Read-only text; the label is the text, one row per line."""

    key: str = ""
    label: str = ""
    focusable = False


@dataclass
class TextField(Field):
    text: str = ""
    cursor: int = field(default=-1)
    offset: int = 0

    def __post_init__(self) -> None:
        if self.cursor < 0:
            self.cursor = len(self.text)

    def value(self) -> str:
        return self.text

    def handle(self, key: Key) -> bool:
        if printable(key):
            self.text = self.text[:self.cursor] + key + self.text[self.cursor:]
            self.cursor += 1
        elif key in BACKSPACE_KEYS:
            if self.cursor:
                self.text = self.text[:self.cursor - 1] + self.text[self.cursor:]
                self.cursor -= 1
        elif key == KEY_DC:
            self.text = self.text[:self.cursor] + self.text[self.cursor + 1:]
        elif key == KEY_LEFT:
            self.cursor = max(0, self.cursor - 1)
        elif key == KEY_RIGHT:
            self.cursor = min(len(self.text), self.cursor + 1)
        elif key in (KEY_HOME, "\x01"):
            self.cursor = 0
        elif key in (KEY_END, "\x05"):
            self.cursor = len(self.text)
        elif key == "\x15":  # Ctrl+U clears the field
            self.text, self.cursor = "", 0
        else:
            return False
        return True

    def window(self, width: int) -> tuple[str, int]:
        """Return the visible part of the text for a box of width columns, and the cursor column in it."""
        width = max(1, width)
        if self.cursor < self.offset:
            self.offset = self.cursor
        elif self.cursor >= self.offset + width:
            self.offset = self.cursor - width + 1
        self.offset = max(0, min(self.offset, max(0, len(self.text) - width + 1)))
        return self.text[self.offset:self.offset + width], self.cursor - self.offset


@dataclass
class Checkbox(Field):
    checked: bool = False

    def value(self) -> bool:
        return self.checked

    def handle(self, key: Key) -> bool:
        if key == " ":
            self.checked = not self.checked
            return True
        return False


@dataclass
class Choice(Field):
    options: tuple[str, ...] = ()
    index: int = 0

    def value(self) -> str:
        return self.options[self.index]

    def handle(self, key: Key) -> bool:
        if key in (KEY_RIGHT, " "):
            self.index = (self.index + 1) % len(self.options)
        elif key == KEY_LEFT:
            self.index = (self.index - 1) % len(self.options)
        else:
            return False
        return True


@dataclass
class Button(Field):
    action: str = SUBMIT


# A row is a list of (text, style) segments; style is "normal", "focus", "dim", "error" or "title".
Row = list[tuple[str, str]]


class Form:
    def __init__(self, title: str, fields: list[Field],
                 validate: Callable[[Values], dict[str, str]] | None = None, ok: str = "OK"):
        self.title = title
        self.fields = fields
        self.buttons = [Button("ok", ok, action=SUBMIT), Button("cancel", "Cancel", action=CANCEL)]
        self.validate = validate
        self.errors: dict[str, str] = {}
        self.context: dict = {}  # data the caller keeps with the form
        self.focus = 0
        self.focus_first()

    def values(self) -> Values:
        return {f.key: f.value() for f in self.fields if f.key}

    def enabled(self, f: Field) -> bool:
        return f.enabled_if is None or bool(f.enabled_if(self.values()))

    def stops(self) -> list[Field]:
        """The fields that can take the focus, in order, followed by the buttons."""
        return [f for f in self.fields if f.focusable and self.enabled(f)] + self.buttons

    def focused(self) -> Field:
        stops = self.stops()
        self.focus = min(self.focus, len(stops) - 1)
        return stops[self.focus]

    def focus_first(self) -> None:
        self.focus = 0

    def focus_key(self, key: str) -> None:
        for i, f in enumerate(self.stops()):
            if f.key == key:
                self.focus = i
                return

    def move(self, step: int) -> None:
        current = self.focused()
        stops = self.stops()
        self.focus = (stops.index(current) + step) % len(stops)

    def submit(self) -> str | None:
        self.errors = {}
        if self.validate is not None:
            values = {k: v for k, v in self.values().items()
                      if self.enabled(next(f for f in self.fields if f.key == k))}
            self.errors = self.validate(values) or {}
        if self.errors:
            self.focus_key(next(iter(self.errors)))
            return None
        return SUBMIT

    def handle_key(self, key: Key) -> str | None:
        """Handle a key. Return SUBMIT when the form is valid and submitted, CANCEL when closed, else None."""
        if key == ESC:
            return CANCEL
        if key == CTRL_S:
            return self.submit()
        current = self.focused()
        if key in (TAB, KEY_DOWN):
            self.move(1)
        elif key in (KEY_BTAB, KEY_UP):
            self.move(-1)
        elif key in ENTER_KEYS:
            if isinstance(current, Button):
                return self.submit() if current.action == SUBMIT else CANCEL
            stops = self.stops()
            if stops[stops.index(current) + 1] is self.buttons[0]:
                return self.submit()  # Enter on the last field submits
            self.move(1)
        elif isinstance(current, Button):
            if key in (KEY_LEFT, KEY_RIGHT):
                self.move(1 if key == KEY_RIGHT else -1)
        else:
            if current.handle(key):
                self.errors.pop(current.key, None)
        return None

    def render(self, width: int) -> tuple[list[Row], tuple[int, int] | None, int]:
        """Return the rows, the (row, column) of the text cursor or None, and the row of the focused field."""
        focused = self.focused()
        label_width = max((len(f.label) for f in self.fields if isinstance(f, (TextField, Choice))), default=0) + 1
        rows: list[Row] = []
        cursor = None
        focus_row = 0
        for f in self.fields:
            enabled = self.enabled(f)
            style = "focus" if f is focused else ("normal" if enabled else "dim")
            if f is focused:
                focus_row = len(rows)
            if isinstance(f, Label):
                for line in f.label.splitlines() or [""]:
                    rows.append([(line, "dim" if f.enabled_if and not enabled else "normal")])
                continue
            if isinstance(f, TextField):
                head = f"{f.label + ':':<{label_width}} "
                box = max(1, width - len(head) - 2)
                text, col = f.window(box)
                rows.append([(head, "normal" if enabled else "dim"), (f"[{text:<{box}}]", style)])
                if f is focused:
                    cursor = (len(rows) - 1, len(head) + 1 + col)
            elif isinstance(f, Checkbox):
                rows.append([(f"[{'x' if f.checked else ' '}] {f.label}", style)])
            elif isinstance(f, Choice):
                head = f"{f.label + ':':<{label_width}} "
                rows.append([(head, "normal" if enabled else "dim"), (f"< {f.value()} >", style)])
            if f.key in self.errors:
                rows.append([(f"  ! {self.errors[f.key]}", "error")])
        rows.append([])
        buttons: Row = []
        for b in self.buttons:
            if b is focused:
                focus_row = len(rows)
            buttons += [(f"[ {b.label} ]", "focus" if b is focused else "normal"), ("  ", "normal")]
        rows.append(buttons)
        return rows, cursor, focus_row
