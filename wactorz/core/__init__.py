# SPDX-License-Identifier: Apache-2.0
"""The actor model itself, each name loaded when it is first used."""

from typing import TYPE_CHECKING

from .._on_first_use import loader

if TYPE_CHECKING:
    from .actor import Actor, ActorState, Message, MessageType
    from .registry import ActorRegistry, ActorSystem
else:
    __getattr__, __dir__ = loader(
        __name__,
        {
            ".actor": (
                "Actor",
                "ActorState",
                "Message",
                "MessageType",
            ),
            ".registry": (
                "ActorRegistry",
                "ActorSystem",
            ),
        },
    )

__all__ = [
    "Actor",
    "ActorRegistry",
    "ActorState",
    "ActorSystem",
    "Message",
    "MessageType",
]
