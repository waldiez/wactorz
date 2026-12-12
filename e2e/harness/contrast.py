# SPDX-License-Identifier: Apache-2.0
"""Non-text contrast, WCAG 2.2's 1.4.11, for the controls whose edge says what they are.

A text field, a list to choose from or a switch is found by its edge: nothing
in it says "type here". So that edge, its border or else its fill, must be at
least 3:1 against what is behind it. A button is left out: its words name it,
and its edge is decoration the criterion does not ask for. So is a checkbox or
radio the browser draws as it always does, and a control that is hidden or
cannot be pressed now. So is a slider: what shows of it is its track and thumb,
drawn by rules a page cannot read back, and the frontend's unit tests hold
those to the field line's colour.

What is behind is worked out by laying each painted background over the one
under it, up to the first that is solid, on the page's canvas (white, as a
browser's is) when none is.
"""

from playwright.sync_api import Page

#: The least ratio an edge may have against what is behind it.
MINIMUM = 3.0

_MEASURE = """
minimum => {
    const parse = c => {
        const m = c.match(/[\\d.]+/g);
        return m && m.length >= 3 ? { r: +m[0], g: +m[1], b: +m[2], a: m[3] === undefined ? 1 : +m[3] } : null;
    };
    const lum = ({ r, g, b }) => {
        const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
    };
    const over = (top, under) => ({
        r: top.r * top.a + under.r * (1 - top.a),
        g: top.g * top.a + under.g * (1 - top.a),
        b: top.b * top.a + under.b * (1 - top.a),
        a: 1,
    });
    const behind = el => {
        const layers = [];
        for (let p = el.parentElement; p; p = p.parentElement) {
            const c = parse(getComputedStyle(p).backgroundColor);
            if (c && c.a > 0) {
                layers.push(c);
                if (c.a === 1) break;
            }
        }
        let base = { r: 255, g: 255, b: 255, a: 1 };
        for (const c of layers.reverse()) base = over(c, base);
        return base;
    };
    const ratio = (a, b) => {
        const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
        return (x + 0.05) / (y + 0.05);
    };
    const fields = "input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=range]), "
        + "select, textarea, "
        + "input[type=checkbox], input[type=radio], [role=checkbox], [role=radio], [role=switch]";
    const drawnByBrowser = el => el.tagName === "INPUT" && ["checkbox", "radio"].includes(el.type)
        && getComputedStyle(el).appearance !== "none";
    const found = [];
    for (const el of document.querySelectorAll(fields)) {
        if (el.disabled || el.closest("[inert], [aria-hidden='true']") || drawnByBrowser(el)) continue;
        const s = getComputedStyle(el);
        const box = el.getBoundingClientRect();
        if (s.display === "none" || s.visibility === "hidden" || s.opacity === "0" || !box.width || !box.height) continue;
        const back = behind(el);
        const border = parse(s.borderTopColor);
        const fill = parse(s.backgroundColor);
        const edge = parseFloat(s.borderTopWidth) > 0 && border && border.a > 0 ? ["border", border]
            : fill && fill.a > 0 ? ["fill", fill] : null;
        if (!edge) {
            found.push({ el, what: "no edge", ratio: 1 });
            continue;
        }
        const r = ratio(over(edge[1], back), back);
        if (r < minimum) found.push({ el, what: edge[0], ratio: r });
    }
    return [...new Set(found.map(({ el, what, ratio }) => {
        const name = (el.getAttribute("aria-label") || el.getAttribute("placeholder") || el.id || "").trim();
        return `${el.tagName.toLowerCase()}${el.type ? "[" + el.type + "]" : ""} "${name.slice(0, 40)}", `
            + `its ${what} ${Math.round(ratio * 100) / 100}:1 against what is behind it`;
    }))];
}
"""


def faint_edges(page: Page) -> list[str]:
    """The fields and switches on ``page`` now whose edge is under 3:1, one line each."""
    return [f"non-text-contrast: {line}" for line in page.evaluate(_MEASURE, MINIMUM)]
