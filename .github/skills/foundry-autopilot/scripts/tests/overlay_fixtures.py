"""Supply structured SDK outputs to overlay tests without a live model or tenant."""

from importlib import import_module


def turn_intent(semantic, **overrides):
    fields = semantic.TurnIntent.model_json_schema()["properties"]
    empty = {"boolean": False, "integer": 0, "string": ""}
    neutral = {
        name: field["enum"][0] if "enum" in field else
        [] if field["type"] == "array" else empty[field["type"]]
        for name, field in fields.items()
    }
    return semantic.TurnIntent.model_validate(neutral | overrides)


def semantic_scope(package, message, *, authorized=False, interpreter=None, **fields):
    semantic = import_module(f"{package}.semantic_intent")

    async def interpret(_instructions, _payload, _schema):
        return {"authorized": authorized, "source_span": message if authorized else ""}

    return semantic.intent_scope(semantic.SemanticContext(
        turn_intent(semantic, **fields), message, (), interpreter or interpret,
    ))
