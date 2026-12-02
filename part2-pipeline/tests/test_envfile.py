"""The .env reader: parsing, precedence, and that it never reports values."""
import tempfile
import unittest
from pathlib import Path

from pipeline import envfile


class ParseTest(unittest.TestCase):
    def test_lines_comments_quotes_and_export(self):
        text = '# note\n\nA=1\nB = "two words"\nexport C=\'x\'\nD=val # trailing\nnot a line\nE=\n'
        self.assertEqual(envfile.parse(text), {"A": "1", "B": "two words", "C": "x", "D": "val", "E": ""})

    def test_a_hash_inside_quotes_or_without_space_is_kept(self):
        self.assertEqual(envfile.parse('A="x # y"\nB=ab#cd'), {"A": "x # y", "B": "ab#cd"})


class LoadTest(unittest.TestCase):
    def write(self, text):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / ".env"
        path.write_text(text, encoding="utf-8")
        return path

    def test_fills_missing_values_and_returns_names_only(self):
        env = {}
        applied = envfile.load(self.write("OPENAI_API_KEY=secret-value\nOPENAI_MODEL=\n"), env)
        self.assertEqual(env, {"OPENAI_API_KEY": "secret-value"})
        self.assertEqual(applied, ["OPENAI_API_KEY"])
        self.assertNotIn("secret-value", repr(applied))

    def test_the_terminals_variable_wins_over_the_file(self):
        env = {"OPENAI_API_KEY": "from-terminal"}
        envfile.load(self.write("OPENAI_API_KEY=from-file\n"), env)
        self.assertEqual(env["OPENAI_API_KEY"], "from-terminal")

    def test_no_file_is_fine(self):
        self.assertEqual(envfile.load(Path("does-not-exist") / ".env", {}), [])

    def test_a_byte_order_mark_from_windows_editors_is_ignored(self):
        env = {}
        path = self.write("")
        path.write_bytes(b"\xef\xbb\xbfOPENAI_API_KEY=k\r\n")
        envfile.load(path, env)
        self.assertEqual(env, {"OPENAI_API_KEY": "k"})


if __name__ == "__main__":
    unittest.main()
