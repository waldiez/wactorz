/**
 * SPDX-License-Identifier: Apache-2.0
 */
import { describe, expect, it } from "vitest";

import { faded, token } from "../ui/colour";

describe("colours in code", () => {
    it("names a token by its role", () => {
        expect(token("danger")).toBe("var(--af-danger)");
    });

    it("fades a token, which appending a hex alpha cannot", () => {
        expect(faded(token("danger"), 0.27)).toBe("color-mix(in srgb, var(--af-danger) 27%, transparent)");
    });

    it("fades a plain value handed in from outside the same way", () => {
        expect(faded("#ff00ff", 0.5)).toBe("color-mix(in srgb, #ff00ff 50%, transparent)");
    });

    it("keeps a strength between none and full", () => {
        expect(faded("#ff00ff", 1.4)).toContain(" 100%,");
        expect(faded("#ff00ff", -1)).toContain(" 0%,");
    });
});
