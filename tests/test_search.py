"""The trace's one search text: which kind it is and what it parses to."""

from __future__ import annotations

import subprocess
import sys
import unittest

from can_toolbox.canlog.condition import ConditionError
from can_toolbox.canlog.search import classify, has_operator, parse_search
from can_toolbox.canlog.view import QueryError


class ClassifyTests(unittest.TestCase):
    def test_blank_is_none(self):
        for text in ("", "   ", "\t"):
            self.assertEqual(parse_search(text).kind, "none")

    def test_frame_queries(self):
        for text in ("100, 200-2FF, 18FF00x, Engine", "Engine", "18FF0001x", "a-b"):
            search = parse_search(text)
            self.assertEqual(search.kind, "frames", text)
            self.assertTrue(search.query)

    def test_conditions(self):
        for text in ("EngSpeed > 3000", 'Gear == "P"', "not (A < 1) and B != 2", "A>=1", "A<=1"):
            search = parse_search(text)
            self.assertEqual(search.kind, "condition", text)
            self.assertIsNotNone(search.condition)

    def test_operator_inside_quotes_is_not_an_operator(self):
        self.assertFalse(has_operator('"a>b"'))
        self.assertFalse(has_operator("'a=b' x"))
        self.assertTrue(has_operator('"a" > 1'))
        self.assertEqual(classify('"a>b"'), "frames")

    def test_escaped_quote_does_not_end_the_string(self):
        self.assertFalse(has_operator(r'"a\"b>c"'))

    def test_regex_is_always_a_frame_query(self):
        search = parse_search("a>b", regex=True)
        self.assertEqual(search.kind, "frames")
        self.assertTrue(search.query.pattern)

    def test_invalid_condition_raises_and_never_falls_back(self):
        with self.assertRaises(ConditionError):
            parse_search("EngSpeed = 3000")
        with self.assertRaises(ConditionError):
            parse_search("EngSpeed >")

    def test_invalid_regex_raises(self):
        with self.assertRaises(QueryError):
            parse_search("(", regex=True)


class ImportTests(unittest.TestCase):
    def test_module_imports_no_gui_and_no_cantools(self):
        code = ("import sys, can_toolbox.canlog.search;"
                "bad=[m for m in ('PySide6','cantools') if m in sys.modules];"
                "sys.exit(1 if bad else 0)")
        self.assertEqual(subprocess.run([sys.executable, "-c", code]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
