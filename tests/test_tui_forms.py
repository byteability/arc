import unittest

from arc.tui.forms import (CANCEL, CTRL_S, ESC, KEY_BACKSPACE, KEY_BTAB, KEY_DC, KEY_DOWN, KEY_END, KEY_HOME,
                           KEY_LEFT, KEY_RIGHT, KEY_UP, SUBMIT, Checkbox, Choice, Form, Label, TextField)


def type_text(form, text):
    for ch in text:
        form.handle_key(ch)


class TextFieldTests(unittest.TestCase):
    def test_edit(self):
        f = TextField("t", "T", text="ac")
        f.handle(KEY_LEFT)
        f.handle("b")
        self.assertEqual((f.text, f.cursor), ("abc", 2))
        f.handle(KEY_BACKSPACE)
        self.assertEqual(f.text, "ac")
        f.handle(KEY_HOME)
        f.handle(KEY_DC)
        self.assertEqual((f.text, f.cursor), ("c", 0))
        f.handle(KEY_END)
        self.assertEqual(f.cursor, 1)
        f.handle("\x15")
        self.assertEqual((f.text, f.cursor), ("", 0))
        self.assertFalse(f.handle(KEY_UP))

    def test_unicode(self):
        f = TextField("t", "T")
        f.handle("é")
        self.assertEqual(f.text, "é")

    def test_window_scrolls_to_cursor(self):
        f = TextField("t", "T", text="abcdefghij")
        self.assertEqual(f.window(4), ("hij", 3))
        f.handle(KEY_HOME)
        self.assertEqual(f.window(4), ("abcd", 0))


class FormTests(unittest.TestCase):
    def make(self, validate=None):
        create = lambda v: v.get("mode") == "create"  # noqa: E731
        return Form("Test", [
            Label(label="info"),
            TextField("name", "Name"),
            Checkbox("force", "Force"),
            Choice("mode", "Mode", options=("skip", "create")),
            TextField("repo", "Repo", enabled_if=create),
        ], validate=validate)

    def test_focus_skips_labels_and_disabled_fields(self):
        form = self.make()
        self.assertEqual(form.focused().key, "name")
        form.handle_key("\t")
        form.handle_key(KEY_DOWN)
        self.assertEqual(form.focused().key, "mode")
        form.handle_key("\t")
        self.assertEqual(form.focused().key, "ok")  # repo is disabled
        form.handle_key(KEY_BTAB)
        form.handle_key(KEY_RIGHT)  # mode -> create enables repo
        form.handle_key("\t")
        self.assertEqual(form.focused().key, "repo")
        form.handle_key(KEY_UP)
        self.assertEqual(form.focused().key, "mode")

    def test_values(self):
        form = self.make()
        type_text(form, "x y")
        form.handle_key("\t")
        form.handle_key(" ")
        form.handle_key("\t")
        form.handle_key(KEY_LEFT)
        self.assertEqual(form.values(), {"name": "x y", "force": True, "mode": "create", "repo": ""})

    def test_space_types_in_text_field(self):
        form = self.make()
        form.handle_key(" ")
        self.assertEqual(form.values()["name"], " ")

    def test_enter_moves_then_submits_on_last_field(self):
        form = self.make()
        self.assertIsNone(form.handle_key("\r"))
        self.assertEqual(form.focused().key, "force")
        form.handle_key("\r")
        self.assertEqual(form.handle_key("\r"), SUBMIT)  # mode is the last enabled field

    def test_buttons(self):
        form = self.make()
        form.focus_key("ok")
        self.assertEqual(form.handle_key("\n"), SUBMIT)
        form.handle_key(KEY_RIGHT)
        self.assertEqual(form.focused().key, "cancel")
        self.assertEqual(form.handle_key("\n"), CANCEL)

    def test_escape_and_ctrl_s(self):
        self.assertEqual(self.make().handle_key(ESC), CANCEL)
        self.assertEqual(self.make().handle_key(CTRL_S), SUBMIT)

    def test_validation_keeps_form_open(self):
        seen = []

        def validate(values):
            seen.append(values)
            return {} if values["name"] else {"name": "name is required"}

        form = self.make(validate)
        form.focus_key("force")
        self.assertIsNone(form.handle_key(CTRL_S))
        self.assertEqual(form.focused().key, "name")
        self.assertNotIn("repo", seen[0])  # disabled fields are not validated
        rows, _, _ = form.render(60)
        self.assertIn([("  ! name is required", "error")], rows)
        form.handle_key("a")
        self.assertEqual(form.errors, {})
        self.assertEqual(form.handle_key(CTRL_S), SUBMIT)

    def test_render(self):
        form = self.make()
        type_text(form, "abc")
        rows, cursor, focus_row = form.render(40)
        text = ["".join(t for t, _ in row) for row in rows]
        self.assertEqual(text[0], "info")
        self.assertTrue(text[1].startswith("Name: ["))
        self.assertEqual(len(text[1]), 40)
        self.assertEqual(text[2], "[ ] Force")
        self.assertEqual(text[3], "Mode: < skip >")
        self.assertEqual(rows[4][1][1], "dim")  # repo disabled
        self.assertEqual(text[-1], "[ OK ]  [ Cancel ]  ")
        self.assertEqual((cursor, focus_row), ((1, len("Name: [abc")), 1))


if __name__ == "__main__":
    unittest.main()
