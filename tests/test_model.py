"""The one door to the model."""

import json

import pytest

from semlayer.models import router

QUESTION = ("tables", "a question nobody recorded", router.shape({"a": router.TEXT}))


def test_without_a_key_only_recorded_replies_are_given(signed):
    with pytest.raises(router.NoModel, match="no model is set"):
        router.ask(*QUESTION)


def test_personal_data_only_goes_to_a_model_that_may_see_it(signed, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "x")
    monkeypatch.setenv("LLM_DATA_CLASSES", "internal")
    monkeypatch.setattr(router, "send", lambda *a: pytest.fail("it was sent"))
    with pytest.raises(router.NotAllowed, match="may not see personal data"):
        router.ask(*QUESTION, data_class="personal")


def test_a_reply_is_recorded_and_given_again(signed, monkeypatch, tmp_path):
    monkeypatch.setattr(router.config, "RECORDINGS", tmp_path)
    monkeypatch.setenv("LLM_API_KEY", "x")
    monkeypatch.setattr(router, "send", lambda *a: ('{"a": "yes"}', 5, 90))
    assert router.ask(*QUESTION) == {"a": "yes"}
    monkeypatch.setattr(router, "send", lambda *a: pytest.fail("it was sent again"))
    assert router.ask(*QUESTION) == {"a": "yes"}
    (saved,) = tmp_path.iterdir()
    assert set(json.loads(saved.read_text())) == {*("job", "model", "think", "seconds", "tokens_in", "tokens", "prompt", "reply")}


def test_a_long_prompt_is_kept_with_its_two_ends():
    """The middle is the same for every question. The reply is found by all of the prompt."""
    kept = router.shortened("a" * 5000 + "b" * 20000)
    assert kept.startswith("a" * 600 + "\n") and kept.endswith("\n" + "b" * 3000) and "21,400 characters" in kept
    assert router.shortened("a" * 4000) == "a" * 4000


def test_a_reply_that_runs_on_is_asked_again(monkeypatch):
    """A small model can repeat itself until it is cut off. The next try is a bit less fixed."""
    from types import SimpleNamespace as N

    asked = []

    class Server:
        def __init__(self, **_):
            self.chat = N(completions=N(create=self.create))

        def create(self, **said):
            asked.append(said["temperature"])
            text, end = ("{", "length") if len(asked) == 1 else ("{}", "stop")
            return [
                N(usage=None, choices=[N(delta=N(content=text), finish_reason=end)]),
                N(usage=N(completion_tokens=2, prompt_tokens=30), choices=[]),
            ]

    monkeypatch.setenv("LLM_BASE_URL", "http://localhost")
    monkeypatch.setenv("LLM_API_KEY", "x")
    monkeypatch.setenv("LLM_MODEL", "x")
    monkeypatch.setattr(router, "OpenAI", Server)
    assert router.send("q", {}, False) == ("{}", 4, 60)  # the try that was cut off was paid for as well
    assert asked == [0, 0.3]
