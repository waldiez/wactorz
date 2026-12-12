/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * A field's error, said beside it (WCAG 2.2, 3.3.1 and 3.3.3).
 *
 * A field that refuses what was typed says what is wrong and what it takes, on
 * a line under it that a screen reader announces when it appears; the field is
 * marked invalid and described by that line until it is put right.
 */
import { el } from "./dom";

let made = 0;

/** The line that says what is wrong with a field, and the marks on the field that point to it. */
export class FieldError {
    readonly element: HTMLElement;

    constructor(
        private readonly field: HTMLElement,
        element?: HTMLElement,
    ) {
        made += 1;
        this.element = element ?? el("p", "af-field-error");
        if (!this.element.id) {
            this.element.id = `af-field-error-${made}`;
        }
        this.element.setAttribute("role", "alert");
        if (!element) {
            this.element.hidden = true;
        }
    }

    /** Say ``why`` under the field, and mark the field invalid. */
    say(why: string): void {
        this.element.textContent = why;
        this.element.hidden = false;
        this.field.setAttribute("aria-invalid", "true");
        const ids = (this.field.getAttribute("aria-describedby") ?? "").split(" ").filter(Boolean);
        if (!ids.includes(this.element.id)) {
            this.field.setAttribute("aria-describedby", [...ids, this.element.id].join(" "));
        }
    }

    /** Take the error away once the field is being put right; a field with none is left as it is. */
    clear(): void {
        if (this.field.getAttribute("aria-invalid") !== "true") {
            return;
        }
        this.element.hidden = true;
        this.element.textContent = "";
        this.field.removeAttribute("aria-invalid");
        const ids = (this.field.getAttribute("aria-describedby") ?? "")
            .split(" ")
            .filter(id => id && id !== this.element.id);
        if (ids.length) {
            this.field.setAttribute("aria-describedby", ids.join(" "));
        } else {
            this.field.removeAttribute("aria-describedby");
        }
    }
}

/** ``field`` with its error line under it, as one node to place; typing in it takes the error away. */
export function withError(field: HTMLInputElement | HTMLTextAreaElement): {
    node: HTMLElement;
    error: FieldError;
} {
    const error = new FieldError(field);
    field.addEventListener("input", () => error.clear());
    const node = el("div", "af-field");
    node.append(field, error.element);
    return { node, error };
}
