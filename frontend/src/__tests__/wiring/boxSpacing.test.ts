/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * A Wiring box keeps its words whole under a reader's own text spacing (WCAG
 * 2.2, 1.4.12). The layout sizes a box to its lines and a little room above and
 * below; that room is centring, not padding, so taller lines take it rather
 * than being squeezed and cut. The chosen box is filled rather than ringed,
 * so it is told from the focused one. The page lays nothing out here: the
 * rules are what is checked, and the end-to-end run's browser is the check
 * beside this.
 */
import { describe, it, expect } from "vitest";

// `?raw` rather than node:fs, as the other source-reading tests do.
import css from "../../styles/dashboard-wiring.css?raw";

/** The declarations of the first rule whose selector is exactly `selector`. */
function rule(selector: string): Record<string, string> {
    const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const found = new RegExp(`(?:^|\\})\\s*${escaped}\\s*\\{([^}]*)\\}`, "m").exec(css);
    expect(found, `no rule for ${selector}`).not.toBeNull();
    const declarations: Record<string, string> = {};
    for (const part of (found?.[1] ?? "").replace(/\/\*[\s\S]*?\*\//g, "").split(";")) {
        const [name, ...value] = part.split(":");
        if (name?.trim() && value.length) {
            declarations[name.trim()] = value.join(":").trim();
        }
    }
    return declarations;
}

describe("a Wiring box under text spacing", () => {
    it.each([".af-wire-node", ".af-wire-node.topic"])(
        "has no padding above or below its lines: %s",
        selector => {
            expect(rule(selector)["padding"]).toMatch(/^0 \d+px$/);
        },
    );

    it("centres its lines, which never shrink", () => {
        expect(rule(".af-wire-node")["justify-content"]).toBe("center");
        expect(rule(".af-wire-node-name,\n.af-wire-node-line")["flex-shrink"]).toBe("0");
    });
});

describe("the chosen Wiring box", () => {
    it("is filled, not ringed, so it is told from the focused box, which is", () => {
        const fills = [...css.matchAll(/\.af-wire-node\[aria-pressed="true"\]\s*\{([^}]*)\}/g)].map(
            m => m[1] ?? "",
        );
        expect(fills.join("")).toContain("background: var(--af-info-muted)");
        expect(fills.join("")).not.toContain("box-shadow");
        expect(rule(".af-wire-node:focus-visible")["outline"]).toBe("2px solid var(--af-focus)");
        // After every kind's own fill, or one of them would hide it.
        const chosenAt = css.lastIndexOf('.af-wire-node[aria-pressed="true"]');
        for (const kind of [".af-wire-node.operator {", ".af-wire-node.apart {"]) {
            expect(css.indexOf(kind)).toBeLessThan(chosenAt);
        }
    });
});
