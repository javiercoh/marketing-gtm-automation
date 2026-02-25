"""Tests for shared.utils.csv_handler."""

from shared.utils.csv_handler import csv_text_to_rows, rows_to_csv_text


class TestRowsToCsvText:
    def test_basic_conversion(self):
        rows = [{"profileUrl": "https://li/alice", "message": "Hi Alice"}]
        text = rows_to_csv_text(rows)
        assert "profileUrl" in text
        assert "https://li/alice" in text

    def test_multiple_rows(self):
        rows = [
            {"a": "1", "b": "2"},
            {"a": "3", "b": "4"},
        ]
        text = rows_to_csv_text(rows)
        lines = text.strip().split("\n")
        assert len(lines) == 3  # header + 2 data rows

    def test_explicit_headers(self):
        rows = [{"a": "1", "b": "2", "c": "3"}]
        text = rows_to_csv_text(rows, headers=["a", "b"])
        assert "c" not in text.split("\n")[0]

    def test_empty_rows(self):
        assert rows_to_csv_text([]) == ""


class TestCsvTextToRows:
    def test_basic_parse(self):
        text = "name,age\nAlice,30\nBob,25\n"
        rows = csv_text_to_rows(text)
        assert len(rows) == 2
        assert rows[0]["name"] == "Alice"

    def test_empty_text(self):
        assert csv_text_to_rows("") == []
        assert csv_text_to_rows("   ") == []

    def test_round_trip(self):
        original = [{"x": "hello", "y": "world"}]
        text = rows_to_csv_text(original)
        parsed = csv_text_to_rows(text)
        assert parsed == original
