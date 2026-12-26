from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage

from app.agents.localize import localize_reply


class FakeModel:
    def __init__(self, reply: str = "", error: Exception | None = None) -> None:
        self.reply = reply
        self.error = error
        self.seen: list[list[Any]] = []

    def invoke(self, messages: list[Any]) -> AIMessage:  # noqa: ANN401
        self.seen.append(messages)
        if self.error is not None:
            raise self.error
        return AIMessage(content=self.reply)


def test_english_and_unsupported_languages_skip_the_model() -> None:
    model = FakeModel("unused")
    assert localize_reply("Hello", None, model) == "Hello"
    assert localize_reply("Hello", "en-IN", model) == "Hello"
    assert localize_reply("Hello", "ta-IN", model) == "Hello"
    assert model.seen == []


def test_hindi_reply_is_translated_with_a_hindi_instruction() -> None:
    model = FakeModel("नमस्ते")
    assert localize_reply("Hello", "hi-IN", model) == "नमस्ते"
    system, user = model.seen[0]
    assert "Hindi" in system.content
    assert user.content == "Hello"


def test_translation_failure_keeps_the_english_reply() -> None:
    assert localize_reply("Hello", "hi-IN", FakeModel(error=RuntimeError("quota"))) == "Hello"
    assert localize_reply("Hello", "hi-IN", FakeModel("   ")) == "Hello"
