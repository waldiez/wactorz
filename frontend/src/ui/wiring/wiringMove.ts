/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * The arrows in the Selected panel that move the chosen box a step at a time,
 * for a pointer that cannot drag (WCAG 2.2, 2.5.7 dragging movements). A step
 * is the one Alt and an arrow key take, and is kept as a pin as a drag is.
 * With the focus on one of them, the arrow keys step it too, with no Alt:
 * the box's own Alt and an arrow can be taken by the browser or the desktop
 * before the page sees them.
 */
import type { Pin } from "../../wiring/layout";
import { el, iconButton } from "../dom";
import { iconMarkup } from "../shell/icons";
import { STEPS, stepped, wayOf } from "./wiringDrag";

/** Where the chosen box stands, and how to keep it somewhere new. */
export interface BoxMove {
    at: Pin;
    to(pin: Pin): void;
}

/** Each arrow: its name, the key that steps the same way, and its icon. */
const ARROWS = [
    ["left", "ArrowLeft", "chevron-left"],
    ["up", "ArrowUp", "chevron-up"],
    ["down", "ArrowDown", "chevron-down"],
    ["right", "ArrowRight", "chevron-right"],
] as const;

/** The arrows that move the chosen box, in a row, with what they are for. */
export function movePad(move: BoxMove): HTMLElement {
    const pad = el("div", "af-wire-move-pad");
    pad.setAttribute("role", "group");
    pad.setAttribute("aria-label", "Move the box");
    for (const [way, key, icon] of ARROWS) {
        const arrow = iconButton(`af-wire-move-arrow ${way}`, `Move ${way}`, iconMarkup(icon, 16));
        // Kept by the redraw a step causes, so the arrow pressed keeps the focus.
        arrow.dataset["key"] = `move:${way}`;
        arrow.setAttribute("aria-keyshortcuts", key);
        arrow.addEventListener("click", () => move.to(stepped(move.at, STEPS[key])));
        pad.append(arrow);
    }
    pad.addEventListener("keydown", e => {
        const way = wayOf(e.key);
        // Alt is the box's own; with it here too, either works. Another modifier is someone else's.
        if (!way || e.ctrlKey || e.metaKey || e.shiftKey) {
            return;
        }
        e.preventDefault();
        move.to(stepped(move.at, way));
    });
    const row = el("div", "af-wire-move");
    row.append(el("p", "af-wire-move-words", "Move it a step, or drag it."), pad);
    return row;
}
