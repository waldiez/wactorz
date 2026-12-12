# SPDX-License-Identifier: Apache-2.0
"""`wait_bounded`: a bounded wait that, unlike ``asyncio.wait_for`` on Python 3.11, never loses a cancellation.

The case that matters is a loop over a call that finishes at once, such as a
generated program's process() with nothing to wait on. There, on 3.11, nearly every
cancellation lands in the instant ``wait_for``'s guarded future completes, and
``wait_for`` returns the result instead of raising: the loop runs on, and a deploy
or a stop goes ahead with the old program still running beside the new one.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from wactorz.core.cancellation import cancel_all_until_done, wait_bounded

#: How many loops are cancelled together. They start in step, so on 3.11 `wait_for`
#: loses the cancellation of most of them in a round, or of none.
LOOPS = 50

#: How many rounds: `wait_for` on 3.11 lost every loop's cancellation in most rounds
#: tried, so a regression slips through all of them rarely.
ROUNDS = 3


async def at_once() -> int:
    return 1


async def spin(bounded: Callable[[Awaitable[int], float], Awaitable[int]]) -> None:
    """Call at_once() under a bound for ever, as a process loop with no poll interval does."""
    while True:
        await bounded(at_once(), 5.0)
        await asyncio.sleep(0)


async def stopped_when_cancelled(
    bounded: Callable[[Awaitable[int], float], Awaitable[Any]],
) -> list[bool]:
    tasks = [asyncio.create_task(spin(bounded)) for _ in range(LOOPS)]
    await asyncio.sleep(0.01)
    for task in tasks:
        task.cancel()
    # Cancelled once each, as a deploy cancels the old program's loop; no asking again.
    await asyncio.wait(tasks, timeout=1.0)
    stopped = [task.done() for task in tasks]
    # Asked again until they stop: one that lost its cancellation must not outlive the test.
    await cancel_all_until_done(tasks, timeout=5.0)
    return stopped


# A regression to `wait_for` leaves loops that never stop: fail on time rather than hang.
@pytest.mark.timeout(20)
async def test_a_loop_over_a_call_that_finishes_at_once_stops_when_cancelled() -> None:
    for _ in range(ROUNDS):
        stopped = await stopped_when_cancelled(wait_bounded)

        assert all(stopped), f"{stopped.count(False)} of {LOOPS} loops ran on after being cancelled"


async def test_it_returns_what_the_awaitable_returns() -> None:
    assert await wait_bounded(at_once(), 1.0) == 1
    assert await wait_bounded(at_once(), None) == 1


async def test_it_gives_up_after_the_timeout_and_stops_what_it_waited_on() -> None:
    finished: list[bool] = []

    async def slow() -> None:
        try:
            await asyncio.sleep(10)
        finally:
            finished.append(True)

    with pytest.raises(TimeoutError):
        await wait_bounded(slow(), 0.01)

    assert finished == [True], (
        "the awaitable was cancelled and wound down before the timeout was raised"
    )
