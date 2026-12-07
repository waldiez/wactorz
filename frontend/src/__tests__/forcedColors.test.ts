/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Every state the dashboard marks (a chosen tab, section, option or box, a
 * switch that is on) is marked in forced colours too, where the browser drops
 * the fills, glows and tints the dashboard marks them with. Each stylesheet's
 * state rules are collected and each must be named in `forced-colors.css`, so
 * a new one cannot be added without its high-contrast mark. The page lays
 * nothing out here: the end-to-end run's browser is the check beside this.
 */
import { describe, it, expect } from "vitest";

// `?raw` rather than node:fs, as the other source-reading tests do.
import forced from "../styles/forced-colors.css?raw";

const ENTRY = import.meta.glob<string>("../app.css", { query: "?raw", import: "default", eager: true });
const STYLES = import.meta.glob<string>("../styles/*.css", { query: "?raw", import: "default", eager: true });

/** A state in a selector: chosen, current, pressed, checked, open or active. */
const STATE =
    /\.active|\.chosen|\.open|\[aria-(?:pressed|checked|selected)="true"\]|\[aria-current[^\]]*\]|:checked/;

/**
 * Selectors that name a state and need no mark of their own here: `.open` on
 * what it shows rather than chooses, an option the system draws, and the
 * parts of a marked control that take the control's colours.
 */
const NOT_STATES = new Set([
    ".af-audio-popover.open",
    ".af-bottom-sheet.open",
    ".af-drop-overlay.open",
    ".af-mention-panel.open",
    ".af-view-more-menu.open",
    "select.af-cfg-input option:checked",
]);

/** Every selector of every rule in `css`, comments and at-rules' own lines left out. */
function selectors(css: string): string[] {
    const bare = css.replace(/\/\*[\s\S]*?\*\//g, "");
    const out: string[] = [];
    for (const match of bare.matchAll(/([^{}]+)\{/g)) {
        const head = (match[1] ?? "").trim();
        if (!head.startsWith("@")) {
            out.push(...head.split(",").map(s => s.trim().replace(/\s+/g, " ")));
        }
    }
    return out;
}

/** The state selectors of the stylesheets, as the controls they mark: a part of a marked control is its control. */
function marked(): Set<string> {
    const found = new Set<string>();
    for (const [file, css] of Object.entries(STYLES)) {
        if (file.endsWith("forced-colors.css")) {
            continue;
        }
        for (const selector of selectors(css)) {
            const state = STATE.exec(selector);
            if (!state || NOT_STATES.has(selector)) {
                continue;
            }
            // Up to the end of the compound the state is on: its parts follow from it.
            const end = selector.indexOf(" ", state.index + state[0].length);
            const control = (end < 0 ? selector : selector.slice(0, end)).replace(/::before$/, "");
            found.add(control);
        }
    }
    return found;
}

describe("forced colours", () => {
    it("is loaded after every other stylesheet, so its marks win", () => {
        const app = ENTRY["../app.css"] ?? "";
        const imports = [...app.matchAll(/@import "([^"]+)"/g)].map(m => m[1]);
        expect(imports.length).toBeGreaterThan(1);
        expect(imports.at(-1)).toBe("./styles/forced-colors.css");
    });

    it("marks every state the dashboard marks", () => {
        // A rule for what is inside a control is not its mark: the control itself must be named.
        const here = selectors(forced)
            .filter(s => !s.endsWith(" *"))
            .map(s => s.replace(/::before$/, ""));
        const missing = [...marked()].filter(
            control => !here.some(s => s === control || s.startsWith(`${control} `)),
        );
        expect(missing).toEqual([]);
    });

    it("fills a chosen control with the theme's highlight, letting the fill through", () => {
        const body = /\.af-view-btn\.active,[\s\S]*?\{([^}]*)\}/.exec(forced)?.[1] ?? "";
        expect(body).toContain("forced-color-adjust: none");
        expect(body).toContain("background: Highlight");
        expect(body).toContain("color: HighlightText");
    });

    it("leaves the marks to forced colours alone", () => {
        expect(forced.trim()).toMatch(/@media \(forced-colors: active\) \{[\s\S]*\}$/);
    });
});
