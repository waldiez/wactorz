/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Moving a box of the wiring by hand: dragged with the pointer, or with Alt
 * and an arrow key while it has the focus, or the arrow key alone once it is
 * chosen. A box that is not chosen leaves the arrows alone, so moving the
 * focus across the drawing moves nothing.
 *
 * A press that moves less than `DRAG_THRESHOLD` is a click and chooses the
 * box; one that moves further drags it, the lines following, and chooses
 * nothing. Where it is let go is handed on to be kept as a pin. The keys move
 * it `KEY_STEP` at a time, so a box can be moved without a pointer, and the
 * Selected panel's arrows (`wiringMove.ts`) the same, so one can be moved
 * without dragging.
 *
 * A box's place is in the drawing's own pixels. Where the drawing is shown
 * larger or smaller than life, the pointer's travel on the screen is divided
 * by that scale, so the box stays under the pointer.
 */
import type { Pin, Placed } from "../../wiring/layout";

/** How far a press must move, in pixels, before it is a drag rather than a click. */
export const DRAG_THRESHOLD = 4;
/** How far Alt and an arrow key move a box, in pixels. */
export const KEY_STEP = 16;

/** Which way a step goes: -1, 0 or 1 across, and the same down. */
export type Way = readonly [number, number];
/** The keys that move a box. */
export type StepKey = "ArrowLeft" | "ArrowRight" | "ArrowUp" | "ArrowDown";

/** The keys that move a box, and which way. */
export const STEPS: Readonly<Record<StepKey, Way>> = {
    ArrowLeft: [-1, 0],
    ArrowRight: [1, 0],
    ArrowUp: [0, -1],
    ArrowDown: [0, 1],
};

/** The way `key` steps a box; nothing for a key that moves none. */
export function wayOf(key: string): Way | undefined {
    return (STEPS as Partial<Record<string, Way>>)[key];
}

/** Where a box standing at `at` goes, moved one step `way`. */
export function stepped(at: Pin, way: Way): Pin {
    return { x: at.x + way[0] * KEY_STEP, y: at.y + way[1] * KEY_STEP };
}

/** What moving a box tells the drawing. */
export interface Mover {
    /** The box stands somewhere new, mid-drag: draw the lines to it again. */
    moving(placed: Placed): void;
    /** The box was let go, or stepped by a key, at `pin`: keep it there. */
    moved(placed: Placed, pin: Pin): void;
    /** How much larger than life the drawing is shown. */
    scale(): number;
}

/** Whether a press just dragged `box`, so the click it ends in chooses nothing. Asked once. */
export function wasDragged(box: HTMLElement): boolean {
    const dragged = box.dataset["dragged"] === "true";
    delete box.dataset["dragged"];
    return dragged;
}

function place(box: HTMLElement, placed: Placed, x: number, y: number): void {
    placed.x = x;
    placed.y = y;
    box.style.left = `${placed.x}px`;
    box.style.top = `${placed.y}px`;
}

/** Whether `box` is the one chosen, which its arrow keys move without Alt. */
function chosen(box: HTMLElement): boolean {
    return box.getAttribute("aria-pressed") === "true";
}

/** Let `box`, standing at `placed`, be dragged and stepped. */
export function movable(box: HTMLElement, placed: Placed, mover: Mover): void {
    const keys = ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"];
    const alt = keys.map(key => `Alt+${key}`);
    // A chosen box is already marked pressed when it is made movable.
    box.setAttribute("aria-keyshortcuts", [...(chosen(box) ? keys : []), ...alt].join(" "));
    box.addEventListener("pointerdown", down => {
        if (down.button !== 0) {
            return;
        }
        const start = { x: down.clientX, y: down.clientY, left: placed.x, top: placed.y };
        let dragging = false;
        box.setPointerCapture?.(down.pointerId);
        const move = (e: PointerEvent): void => {
            const dx = e.clientX - start.x;
            const dy = e.clientY - start.y;
            if (!dragging && Math.hypot(dx, dy) < DRAG_THRESHOLD) {
                return;
            }
            dragging = true;
            box.classList.add("dragging");
            const scale = mover.scale();
            place(box, placed, start.left + dx / scale, start.top + dy / scale);
            mover.moving(placed);
        };
        const end = (): void => {
            box.removeEventListener("pointermove", move);
            box.removeEventListener("pointerup", end);
            box.removeEventListener("pointercancel", end);
            box.classList.remove("dragging");
            if (dragging) {
                box.dataset["dragged"] = "true";
                mover.moved(placed, { x: placed.x, y: placed.y });
            }
        };
        box.addEventListener("pointermove", move);
        box.addEventListener("pointerup", end);
        box.addEventListener("pointercancel", end);
    });
    box.addEventListener("keydown", e => {
        const way = wayOf(e.key);
        // Alt and an arrow move any box; a chosen one, the arrow alone. Another modifier is someone else's.
        if (!way || (!e.altKey && !chosen(box)) || e.ctrlKey || e.metaKey || e.shiftKey) {
            return;
        }
        e.preventDefault();
        const to = stepped(placed, way);
        place(box, placed, to.x, to.y);
        mover.moved(placed, { x: placed.x, y: placed.y });
    });
}
