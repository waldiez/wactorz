# SPDX-License-Identifier: Apache-2.0
"""Reflow, WCAG 2.2's 1.4.10, measured on the page as the browser lays it out.

The dashboard's page never scrolls: each view scrolls inside itself. So content
too wide for the window is not a page to scroll sideways but content cut off at
its edge, out of sight and out of reach. That is what is looked for: anything
drawn that starts inside the window and runs past its right edge, unless it is
inside something that scrolls sideways, which the criterion allows for content
such as a table or a program.

What is moving is waited out first: a notice slides in from the edge, and would
be taken for cut off halfway.
"""

from playwright.sync_api import Page

_MEASURE = """
async () => {
    const nextFrame = () => new Promise(resolve => requestAnimationFrame(resolve));
    for (let round = 0; round < 5; round++) {
        await nextFrame();
        await nextFrame();
        const moving = document.getAnimations().filter(
            a => a.playState === "running" && a.effect && a.effect.getComputedTiming().iterations !== Infinity,
        );
        if (!moving.length) break;
        await Promise.allSettled(moving.map(a => a.finished));
    }
    const scrolls = el => {
        for (let up = el.parentElement; up; up = up.parentElement) {
            const sideways = getComputedStyle(up).overflowX;
            if (sideways === "auto" || sideways === "scroll") return true;
        }
        return false;
    };
    const found = [];
    for (const el of document.querySelectorAll("body *")) {
        const style = getComputedStyle(el);
        const box = el.getBoundingClientRect();
        if (style.visibility === "hidden" || !box.width || !box.height) continue;
        if (el.closest("[inert], [aria-hidden='true']")) continue;
        if (box.left < innerWidth && box.right > innerWidth + 1 && !scrolls(el)) {
            const name = (el.getAttribute("aria-label") || el.textContent || "").trim().slice(0, 40);
            const kind = typeof el.className === "string" && el.className ? "." + el.className.split(" ")[0] : "";
            found.push(`${el.tagName.toLowerCase()}${kind} "${name}", ${Math.round(box.right - innerWidth)} px past the window`);
        }
    }
    // An element cut off cuts what is in it too: the outermost says it.
    return [...new Set(found)].slice(0, 5);
}
"""


def cut_off(page: Page) -> list[str]:
    """What on ``page`` now runs past the window's edge, where nothing scrolls to it, one line each."""
    return [f"reflow: {line}" for line in page.evaluate(_MEASURE)]
