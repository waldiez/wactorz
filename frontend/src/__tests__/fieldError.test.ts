/**
 * SPDX-License-Identifier: Apache-2.0
 */
/** A field's error, said beside it: the line, and the marks on the field that point to it. */
import { describe, it, expect } from "vitest";

import { FieldError, withError } from "../ui/fieldError";

describe("a field's error", () => {
    it("is said on a line the field is described by and marked invalid for, until it is cleared", () => {
        const field = document.createElement("input");
        field.setAttribute("aria-describedby", "hint");
        const error = new FieldError(field);

        expect(error.element.hidden).toBe(true);
        expect(error.element.getAttribute("role")).toBe("alert");
        error.say("Type a number.");
        error.say("Type a number.");
        expect(error.element.hidden).toBe(false);
        expect(error.element.textContent).toBe("Type a number.");
        expect(field.getAttribute("aria-invalid")).toBe("true");
        expect(field.getAttribute("aria-describedby")).toBe(`hint ${error.element.id}`);

        error.clear();
        expect(error.element.hidden).toBe(true);
        expect(field.hasAttribute("aria-invalid")).toBe(false);
        expect(field.getAttribute("aria-describedby")).toBe("hint");
    });

    it("takes no description away from a field that had none of its own", () => {
        const field = document.createElement("input");
        const error = new FieldError(field);

        error.say("No.");
        error.clear();
        expect(field.hasAttribute("aria-describedby")).toBe(false);
    });

    it("uses a line the caller already has, leaving what it says until there is an error", () => {
        const field = document.createElement("textarea");
        const line = document.createElement("p");
        line.textContent = "already answered";
        const error = new FieldError(field, line);

        error.clear();
        expect(line.textContent).toBe("already answered");
        error.say("Type an answer first.");
        expect(field.getAttribute("aria-describedby")).toBe(line.id);
    });

    it("goes as the field is typed in", () => {
        const field = document.createElement("input");
        const { node, error } = withError(field);

        expect(node.firstChild).toBe(field);
        expect(node.lastChild).toBe(error.element);
        error.say("No.");
        field.dispatchEvent(new Event("input"));
        expect(error.element.hidden).toBe(true);
    });
});
