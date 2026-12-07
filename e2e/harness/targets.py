# SPDX-License-Identifier: Apache-2.0
"""Target size, WCAG 2.2's 2.5.8, measured on the page as the browser lays it out.

axe has a rule for it, but it judges only some of what a pointer can press, so
the page is measured here: every control on screen is at least 24 by 24 CSS
pixels, or has room around it. The room is the criterion's own test: a circle
of 24 pixels' diameter on the centre of each smaller control meets no other
control, and no other smaller control's circle.

What the criterion excuses is left out: a link inside a sentence, a control the
browser draws as it always does (a checkbox nobody restyled), and one that
cannot be pressed now: disabled, hidden, or under something else, such as a
notification, that a press on its centre would reach instead. A checkbox in a `<label>` is measured with its label,
which a press on also ticks it.
"""

from playwright.sync_api import Page

#: Smaller than this, on either side, needs room around it.
MINIMUM = 24

_MEASURE = """
minimum => {
    const controls = "a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], "
        + "[role=link], [role=tab], [role=checkbox], [role=radio], [role=switch], [role=menuitem], [role=option]";
    const drawnByBrowser = el => el.tagName === "INPUT"
        && ["checkbox", "radio", "range"].includes(el.type)
        && getComputedStyle(el).appearance !== "none";
    const pressable = el => {
        if (el.disabled || el.closest("[inert], [aria-hidden='true']")) return false;
        const style = getComputedStyle(el);
        const box = el.getBoundingClientRect();
        if (style.display === "none" || style.visibility === "hidden" || box.width === 0 || box.height === 0) {
            return false;
        }
        // Off the window there is nothing to hit, and the control still counts.
        const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        const own = (el.tagName === "INPUT" && el.closest("label")) || el;
        return !hit || own.contains(hit) || hit.contains(own);
    };
    const inSentence = el => el.tagName === "A" && getComputedStyle(el).display === "inline";
    const area = el => {
        const label = el.tagName === "INPUT" ? el.closest("label") : null;
        return (label || el).getBoundingClientRect();
    };
    const found = [];
    const all = [...document.querySelectorAll(controls)].filter(pressable)
        .filter(el => !inSentence(el))
        .filter(el => !(drawnByBrowser(el) && !el.closest("label")));
    const boxes = all.map(area);
    const small = box => box.width < minimum || box.height < minimum;
    all.forEach((el, i) => {
        const box = boxes[i];
        if (!small(box)) return;
        const x = box.left + box.width / 2;
        const y = box.top + box.height / 2;
        const reach = other => Math.hypot(
            Math.max(other.left - x, 0, x - other.right),
            Math.max(other.top - y, 0, y - other.bottom),
        );
        const crowded = boxes.some((other, j) => j !== i && boxes[j] !== box && (
            reach(other) < minimum / 2
            || (small(other) && Math.hypot(other.left + other.width / 2 - x, other.top + other.height / 2 - y) < minimum)
        ));
        if (!crowded) return;
        const name = (el.getAttribute("aria-label") || el.textContent || el.getAttribute("title") || "").trim();
        found.push(`${el.tagName.toLowerCase()} "${name.slice(0, 40)}", `
            + `${Math.round(box.width)} x ${Math.round(box.height)} px, with too little room around it`);
    });
    return [...new Set(found)];
}
"""


def small_targets(page: Page) -> list[str]:
    """The controls on ``page`` now that are under 24 px and crowded, one line each."""
    return [f"target-size: {line}" for line in page.evaluate(_MEASURE, MINIMUM)]
