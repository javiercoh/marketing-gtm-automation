"""Tests for shared.utils.template_engine."""

import tempfile
from pathlib import Path

import pytest

from shared.utils.template_engine import MessageTemplateEngine


@pytest.fixture
def engine(tmp_path: Path) -> MessageTemplateEngine:
    """Engine backed by a temp directory with sample templates."""
    (tmp_path / "poll_promote.txt").write_text(
        "Hey {first_name}, I just posted a poll about {poll_topic}. {poll_url}"
    )
    (tmp_path / "poll_connect.txt").write_text(
        "Hi {first_name}, researching {poll_topic}. Your {industry} expertise would be valuable!"
    )
    return MessageTemplateEngine(templates_dir=tmp_path)


class TestRender:
    def test_basic_render(self, engine):
        result = engine.render("poll_promote.txt", {
            "first_name": "Alice",
            "poll_topic": "AI in Marketing",
            "poll_url": "https://linkedin.com/polls/123",
        })
        assert "Alice" in result
        assert "AI in Marketing" in result
        assert "https://linkedin.com/polls/123" in result

    def test_fallback_for_missing_first_name(self, engine):
        result = engine.render("poll_promote.txt", {
            "poll_topic": "AI",
            "poll_url": "https://link",
        })
        assert "Hey there" in result

    def test_fallback_for_missing_industry(self, engine):
        result = engine.render("poll_connect.txt", {
            "first_name": "Bob",
            "poll_topic": "AI",
        })
        assert "your industry" in result

    def test_missing_template_raises(self, engine):
        with pytest.raises(FileNotFoundError):
            engine.render("nonexistent.txt", {})


class TestValidateLength:
    def test_within_limit(self):
        assert MessageTemplateEngine.validate_length("short", 100) is True

    def test_at_limit(self):
        assert MessageTemplateEngine.validate_length("abc", 3) is True

    def test_exceeds_limit(self):
        assert MessageTemplateEngine.validate_length("long text", 5) is False


class TestTruncateSafe:
    def test_no_truncation_needed(self):
        assert MessageTemplateEngine.truncate_safe("hello", 100) == "hello"

    def test_truncates_at_word_boundary(self):
        text = "hello world this is a long message"
        result = MessageTemplateEngine.truncate_safe(text, 20)
        assert result.endswith("...")
        assert len(result) <= 20

    def test_truncates_very_short_limit(self):
        result = MessageTemplateEngine.truncate_safe("one two three", 10)
        assert result.endswith("...")
        assert len(result) <= 10
