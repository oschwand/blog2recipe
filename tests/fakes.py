"""Test support: a scripted stand-in for ``dspy.LM``.

``dspy.utils.DummyLM`` imports numpy at module level, which this project does not
depend on, so the suite uses its own scripted engine instead. It relies only on
the public engine contract (``complete(Request) -> Response``) and records every
request it receives so tests can assert what the model was shown.
"""

from collections.abc import Callable
from typing import Any

import dspy
from dspy.adapters.chat_adapter import FieldInfoWithName
from dspy.adapters.utils import _get_adapter
from dspy.clients.base_lm import BaseLM
from dspy.lm15 import Message, Response, TextPart, Usage
from pydantic.fields import FieldInfo

Completion = str | Callable[[str, str], str]
"""A canned completion, or a function ``(system, user) -> completion``."""


def completion(signature: type[dspy.Signature] | None = None, /, **fields: Any) -> str:
    """Render a completion in the wire format of the active adapter.

    Plain values take their annotation from ``signature``; a ``(value, annotation)``
    tuple declares a field the signature does not have, such as the ``plan`` field
    ChainOfThought asks for when the model has no native reasoning. Rendering with
    the adapter itself, as ``dspy.utils.DummyLM`` does, keeps the scripted answers
    valid whichever adapter is configured (DSPy 3.5 defaults to XMLAdapter).
    """

    fields_with_values: dict[FieldInfoWithName, Any] = {}
    for name, spec in fields.items():
        value, annotation = spec if isinstance(spec, tuple) else (spec, None)
        if annotation is None:
            info = signature.output_fields[name] if signature is not None and name in signature.output_fields else dspy.OutputField()
        else:
            info = FieldInfo.from_annotation(annotation)
            info.json_schema_extra = {"__dspy_field_type": "output"}
        fields_with_values[FieldInfoWithName(name=name, info=info)] = value
    adapter = _get_adapter()
    return adapter.format_field_with_value(fields_with_values)  # pyright: ignore[reportAttributeAccessIssue]


def _text(parts: Any) -> str:
    return "".join(part.text for part in parts if isinstance(part, TextPart))


class ScriptedEngine:
    """Answers each request with the next canned completion and records the requests."""

    supports_function_calling = False
    supports_reasoning = False
    supports_response_schema = False

    def __init__(self, completions: list[Completion]) -> None:
        self.completions = iter(completions)
        self.requests: list[Any] = []
        self.prompts: list[tuple[str, str]] = []

    def complete(self, request: Any) -> Response:
        self.requests.append(request)
        if request.system is None:
            system = ""
        else:
            system = request.system if isinstance(request.system, str) else _text(request.system)
        user = "\n".join(_text(message.parts) for message in request.messages)
        self.prompts.append((system, user))

        scripted = next(self.completions, None)
        if scripted is None:
            raise RuntimeError("ScriptedLM ran out of completions; last prompt was:\n" + user[-1500:])
        text = scripted(system, user) if callable(scripted) else scripted
        return Response(
            id=None,
            model="scripted",
            message=Message.assistant([TextPart(text)]),
            finish_reason="stop",
            usage=Usage(input_tokens=0, output_tokens=0, total_tokens=0),
        )


class ScriptedLM(BaseLM):
    """A ``dspy.BaseLM`` driven by :class:`ScriptedEngine`: no network, no disk cache."""

    engine_impl: ScriptedEngine

    def __init__(self, completions: list[Completion]) -> None:
        self.engine_impl = ScriptedEngine(completions)
        super().__init__("scripted", "chat", 0.0, 1000, cache=False, engine=self.engine_impl)
