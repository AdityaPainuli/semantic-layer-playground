"""The only door to the model. Every call names its data class, returns a fixed shape, and leaves a row in model_runs.

Replies are recorded. The same question gets the recorded reply back, so a run can be repeated without a model.
"""

import hashlib
import json
import os
import time

from openai import APIConnectionError, APITimeoutError, InternalServerError, OpenAI, RateLimitError

from semlayer import config
from semlayer.audit.steps import MODEL, model_used, note, step, this_question
from semlayer.knowledge.store import system

SYSTEM = "You help describe a company's data in plain business words. Reply with one JSON object and nothing else."


class NotAllowed(Exception):
    pass


class NoModel(Exception):
    pass


def shape(properties, **more):
    """A JSON schema where every property is required and nothing else is allowed."""
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False} | more


def one_of(*choices):
    return {"type": "string", "enum": list(choices)}


TEXT = {"type": "string"}


def ask(job, prompt, schema, data_class="internal", think=True):
    """One question to the model. The reply follows the schema. Code still checks what it says."""
    with step(f"model: {job}", MODEL, messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]):
        reply = recorded_or_new(job, prompt, schema, data_class, think)
        note(reply=reply)
    return reply


def recorded_or_new(job, prompt, schema, data_class, think):
    key = hashlib.sha256(json.dumps([SYSTEM, prompt, schema, think], sort_keys=True).encode()).hexdigest()
    path = config.RECORDINGS / f"{job}-{key[:12]}.json"
    if path.exists() and os.getenv("LLM_REPLAY", "on") == "on":
        saved = json.loads(path.read_text())
        log(job, key, data_class, True, saved["seconds"], saved["tokens"], saved.get("tokens_in"), saved.get("model"))
        return saved["reply"]
    if not os.getenv("LLM_API_KEY"):
        raise NoModel(f"no recorded reply for this {job} question, and no model is set in .env")
    if data_class not in os.getenv("LLM_DATA_CLASSES", "internal").split(","):
        raise NotAllowed(f"this model may not see {data_class} data")
    started = time.time()
    text, tokens, tokens_in = send(prompt, schema, think)
    model = os.getenv("LLM_MODEL")
    reply, seconds = json.loads(text), round(time.time() - started, 1)
    config.RECORDINGS.mkdir(exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "job": job,
                "model": model,
                "think": think,
                "seconds": seconds,
                "tokens_in": tokens_in,
                "tokens": tokens,
                "prompt": shortened(prompt),
                "reply": reply,
            },
            indent=1,
            ensure_ascii=False,
        )
        + "\n"
    )
    log(job, key, data_class, False, seconds, tokens, tokens_in, model)
    return reply


def shortened(prompt, start=600, end=3000):
    """What is kept next to a reply, for a person to read. The words of the ontology and the rules are the same in every prompt
    of a kind, up to 25,000 characters. The question and what was sent back stand at the two ends."""
    left_out = len(prompt) - start - end
    if left_out < start:
        return prompt
    return f"{prompt[:start]}\n\n[{left_out:,} characters are left out here]\n\n{prompt[-end:]}"


def send(prompt, schema, think):
    """Streamed, because the server drops long silent requests. Waits and tries again when it is busy.

    A small model can get stuck and repeat itself until the reply is cut off. Then it gets another try, a bit less fixed.
    Returns the reply, the tokens out and the tokens in, those of a try that was cut off included."""
    client = OpenAI(base_url=os.environ["LLM_BASE_URL"], api_key=os.environ["LLM_API_KEY"], timeout=300, max_retries=0)
    warmth, tokens, tokens_in = 0, 0, 0
    for wait in (5, 15, 30, 30, None):  # a limit for each minute is over after the last one
        try:
            stream = client.chat.completions.create(
                model=os.environ["LLM_MODEL"],
                temperature=warmth,
                max_tokens=12000 if think else 1500,
                stream=True,
                stream_options={"include_usage": True},
                messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                response_format={"type": "json_schema", "json_schema": {"name": "reply", "strict": True, "schema": schema}},
                extra_body={"chat_template_kwargs": {"enable_thinking": think}},
            )
            text, end = "", None
            for chunk in stream:
                if chunk.usage:
                    tokens, tokens_in = tokens + chunk.usage.completion_tokens, tokens_in + chunk.usage.prompt_tokens
                if chunk.choices:
                    text += chunk.choices[0].delta.content or ""
                    end = chunk.choices[0].finish_reason or end
            if end != "length":
                return text, tokens or None, tokens_in or None
            warmth += 0.3
        except (APIConnectionError, APITimeoutError, InternalServerError, RateLimitError):
            if wait is None:
                raise
            time.sleep(wait)
    raise NoModel("the model did not finish its reply")


def log(job, key, data_class, replayed, seconds, tokens, tokens_in, model):
    model_used(model, tokens_in, tokens, replayed=replayed, seconds=seconds)
    with system() as db:
        db.execute(
            "insert into model_runs (question_id, job, prompt_sha256, data_class, replayed, seconds, tokens_out, tokens_in, model) "
            "values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [this_question(), job, key, data_class, replayed, seconds, tokens, tokens_in, model],
        )
