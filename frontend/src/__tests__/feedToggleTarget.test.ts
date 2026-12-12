/**
 * SPDX-License-Identifier: Apache-2.0
 */
import { describe, expect, it } from "vitest";
import feed from "../styles/dashboard-feed.css?raw";

/** The declarations of the rule written exactly as `selector { ... }`. */
function rule(selector: string): Record<string, string> {
    const at = feed.indexOf(`${selector} {`);
    expect(at, `${selector} has a rule`).toBeGreaterThanOrEqual(0);
    const body = feed.slice(feed.indexOf("{", at) + 1, feed.indexOf("}", at));
    return Object.fromEntries(
        body
            .replace(/\/\*[\s\S]*?\*\//g, "")
            .split(";")
            .map(d => d.split(":").map(s => s.trim()))
            .filter(d => d.length === 2 && d[0])
            .map(([k, v]) => [k!, v!]),
    );
}

describe("the Feed's Show the whole message toggle", () => {
    const toggle = rule(".af-feed-toggle");

    it("is at least 24 px square, the WCAG 2.2 target size", () => {
        expect(parseFloat(toggle["width"]!)).toBeGreaterThanOrEqual(24);
        expect(parseFloat(toggle["height"]!)).toBeGreaterThanOrEqual(24);
    });

    it("keeps its row as tall as before: the margins take back what the height adds", () => {
        expect(toggle["margin-block"]).toMatch(/^-\d+px$/);
        expect(parseFloat(toggle["height"]!) + 2 * parseFloat(toggle["margin-block"]!)).toBeLessThanOrEqual(
            12,
        );
    });

    it("takes the place a row that does not open keeps empty, so the columns still line up", () => {
        expect(rule(".af-feed-item:not(.af-feed-expandable)::after")["width"]).toBe(toggle["width"]);
    });
});
