/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Every slider looks the same, in every browser.
 *
 * The thumb is drawn by one rule per engine (`::-webkit-slider-thumb` for
 * Chromium and Safari, `::-moz-range-thumb` for Firefox), and the two must not
 * drift apart. A slider's own `accent-color` would colour it in Firefox only,
 * so none sets one. The page lays nothing out here: what is checked is the
 * stylesheets' rules.
 */
import { describe, it, expect } from "vitest";

// `?raw` rather than node:fs, as the other source-reading tests do.
import cards from "../styles/cards.css?raw";

const STYLES = import.meta.glob<string>("../styles/*.css", { query: "?raw", import: "default", eager: true });

/** The declarations of the first rule whose selector is exactly `selector`. */
function rule(selector: string): Record<string, string> {
    const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const found = new RegExp(`(?:^|\\})\\s*${escaped}\\s*\\{([^}]*)\\}`, "m").exec(cards);
    expect(found, `no rule for ${selector}`).not.toBeNull();
    const declarations: Record<string, string> = {};
    for (const part of (found?.[1] ?? "").split(";")) {
        const [name, ...value] = part.split(":");
        if (name?.trim() && value.length) {
            declarations[name.trim()] = value.join(":").trim();
        }
    }
    return declarations;
}

describe("a slider's thumb", () => {
    it("is the info blue, the same size and shape in both engines", () => {
        const webkit = rule('input[type="range"]::-webkit-slider-thumb');
        const firefox = rule('input[type="range"]::-moz-range-thumb');

        expect(webkit["background"]).toBe("var(--af-info)");
        for (const name of ["background", "width", "height", "border-radius"]) {
            expect(firefox[name], name).toBe(webkit[name]);
        }
    });

    it("sits on the track's middle in Chromium and Safari, which put it at the top", () => {
        const track = parseFloat(rule('input[type="range"]::-webkit-slider-runnable-track')["height"]!);
        const thumb = rule('input[type="range"]::-webkit-slider-thumb');

        expect(parseFloat(thumb["margin-top"]!)).toBe((track - parseFloat(thumb["height"]!)) / 2);
    });

    it("is never coloured by a slider of its own", () => {
        const colouring = Object.entries(STYLES).filter(([, css]) => /accent-color\s*:/.test(css));

        expect(colouring.map(([file]) => file)).toEqual([]);
    });
});

describe("a slider", () => {
    it("is 24 px tall and clear to a pointer, the WCAG 2.2 target size, its track drawn inside", () => {
        const slider = rule('input[type="range"]');

        expect(parseFloat(slider["height"]!)).toBeGreaterThanOrEqual(24);
        expect(slider["background"]).toBe("transparent");
    });

    it("draws the same track in both engines", () => {
        const webkit = rule('input[type="range"]::-webkit-slider-runnable-track');
        const firefox = rule('input[type="range"]::-moz-range-track');

        expect(webkit["background"]).toBe("var(--af-field-line)");
        for (const name of ["background", "height", "border-radius"]) {
            expect(firefox[name], name).toBe(webkit[name]);
        }
    });
});
