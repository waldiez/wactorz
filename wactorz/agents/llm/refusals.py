# SPDX-License-Identifier: Apache-2.0
"""A setting a model refuses: dropped, the request made again, and the model remembered.

Providers send settings that some of their models do not take: a temperature to a
model that only reasons at its own, a reasoning effort to a model without one, a
chat-template switch to a server that does not know it. Each provider says which of
its settings may be dropped and how its API words a refusal of the field itself;
this module does the rest, the same way for all of them:

- a setting a model refused is left out of its later requests, for the rest of the
  process, so the refusal costs one request and not one per call;
- a request refused for such a setting is made once more without it, and again for
  a second setting refused in turn, each at most once;
- the first refusal per model and setting is logged, and that is all.

A value out of range is not a refusal of the field: the model takes the setting, and
the configuration is what needs fixing, so that error reaches the caller.
"""

import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any, TypeVar

logger: logging.Logger = logging.getLogger(__name__)

T = TypeVar("T")

#: How an API says it does not take a field at all, as opposed to a value out of range.
#: Not "invalid": OpenAI words a value out of range "Invalid 'temperature'", which is a
#: setting to fix, not a field to drop.
REFUSAL_PHRASES: tuple[str, ...] = (
    "unknown",
    "not supported",
    "unsupported",
    "does not support",
    "doesn't support",
    "not allowed",
    "not permitted",
    "unrecognized",
    "unexpected",
)

#: OpenAI's error code for a field the model does not take (``param`` names the field).
_UNSUPPORTED_PARAMETER = "unsupported_parameter"

#: OpenAI's error code for a value the model does not take. It is a refusal of the field
#: only when the model takes no value but its own default: a reasoning model's answer to
#: any temperature but 1, "Only the default (1) value is supported".
_UNSUPPORTED_VALUE = "unsupported_value"
_ONLY_THE_DEFAULT = "only the default"

#: How an API words a value it rejects rather than a field it does not take: that is a
#: setting to fix, and reaches the caller.
_VALUE_PHRASES: tuple[str, ...] = (
    "supported values",
    "must be",
    "expected a value",
    "maximum",
    "minimum",
    "between",
    "out of range",
)


@dataclass(frozen=True)
class Droppable:
    """A setting a provider may leave out of a request when its model refuses it."""

    #: The setting's name, as the log line and the per-process memory call it.
    name: str
    #: Whether the request carries it.
    present: Callable[[dict[str, Any]], bool]
    #: Remove it from the request, in place.
    drop: Callable[[dict[str, Any]], None]
    #: Whether an error is the model refusing it.
    refused: Callable[[Exception], bool]


#: The settings each model refused in this process, as (setting, model).
_learned: set[tuple[str, str]] = set()


def forget() -> None:
    """Forget every refusal learned: for tests, which must not inherit each other's."""
    _learned.clear()


def has_refused(model: str, setting: str) -> bool:
    """Whether ``model`` refused ``setting`` earlier in this process."""
    return (setting, model) in _learned


def refuses_field(error: Exception, *fields: str) -> bool:
    """Whether ``error`` refuses one of ``fields`` outright, rather than the value it was sent.

    Read from the error's own ``param`` and ``code`` where the API gives them (OpenAI's
    SDK does), else from its words: the field named, with a phrase that says it is not
    taken at all. A value rejected (an effort the model has no level for, a number out
    of range) is not a refusal of the field: dropping it would hide the setting to fix,
    and remembering it would leave out the model's valid values too. The one value
    refusal that is a field's is a model that takes nothing but its own default.
    """
    said = str(error).lower()
    named = getattr(error, "param", None) in fields or any(f.lower() in said for f in fields)
    if not named:
        return False
    code = getattr(error, "code", None)
    if code == _UNSUPPORTED_VALUE or "unsupported value" in said:
        return _ONLY_THE_DEFAULT in said
    if code == _UNSUPPORTED_PARAMETER and getattr(error, "param", None) in fields:
        return True
    if any(phrase in said for phrase in _VALUE_PHRASES):
        return False
    return any(phrase in said for phrase in REFUSAL_PHRASES)


def leave_out_learned(model: str, params: dict[str, Any], settings: Iterable[Droppable]) -> None:
    """Remove from ``params`` every setting ``model`` already refused, in place."""
    for setting in settings:
        if has_refused(model, setting.name) and setting.present(params):
            setting.drop(params)


async def send_dropping(
    model: str,
    label: str,
    params: dict[str, Any],
    call: Callable[[dict[str, Any]], Awaitable[T]],
    settings: tuple[Droppable, ...],
) -> T:
    """``call(params)``, leaving out what ``model`` refused, and dropping what it refuses now.

    Each setting is dropped at most once, so the request is made at most once more
    per setting; an error that refuses none of them, or one already dropped, is
    raised as it came. ``label`` names the provider in the log line.
    """
    leave_out_learned(model, params, settings)
    dropped: set[str] = set()
    while True:
        try:
            return await call(params)
        except Exception as exc:
            if not drop_refused(model, label, params, exc, settings, dropped):
                raise


def drop_refused(
    model: str,
    label: str,
    params: dict[str, Any],
    error: Exception,
    settings: tuple[Droppable, ...],
    dropped: set[str],
) -> bool:
    """Drop from ``params`` the setting ``error`` refuses, and remember it; whether one was.

    For a caller that makes the request itself and can try again: a stream, before its
    first chunk. ``dropped`` names the settings already dropped from this request, so
    none is dropped twice; the one dropped here is added to it.
    """
    setting = next(
        (s for s in settings if s.name not in dropped and s.present(params) and s.refused(error)),
        None,
    )
    if setting is None:
        return False
    dropped.add(setting.name)
    setting.drop(params)
    if not has_refused(model, setting.name):
        _learned.add((setting.name, model))
        logger.warning(
            "[%s] %s does not accept `%s`; retrying without it and leaving it out "
            "for the rest of this process",
            label,
            model,
            setting.name,
        )
    return True
