/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * A field, a switch and a slider can be told from what is around them, and a
 * chosen option from the others (WCAG 2.2, 1.4.11 non-text contrast: 3:1).
 *
 * Their edges share one token, `--af-field-line`, so its contrast is checked
 * once, on every surface a control may sit on, and each control's rule is
 * checked to name it. A field's fill barely differs from its panel, so the edge
 * is what shows where it is, focused or not. The page lays nothing out here:
 * the stylesheets' rules and the tokens' values are what is checked, and the
 * end-to-end run's browser is the check beside this.
 */
import { describe, it, expect } from "vitest";

// `?raw` rather than node:fs, as the other source-reading tests do.
import base from "../styles/base.css?raw";

const STYLES = import.meta.glob<string>("../styles/*.css", { query: "?raw", import: "default", eager: true });

type Rgb = { r: number; g: number; b: number; a: number };

/** The value a token is given in the dashboard's own (dark) colours. */
function token(name: string): string {
    const found = new RegExp(`${name}:\\s*([^;]+);`).exec(base);
    expect(found, `no token ${name}`).not.toBeNull();
    return (found?.[1] ?? "").trim();
}

function colour(value: string): Rgb {
    const short = /^#([0-9a-f])([0-9a-f])([0-9a-f])$/i.exec(value);
    if (short) {
        return colour(
            `#${short
                .slice(1)
                .map(d => `${d}${d}`)
                .join("")}`,
        );
    }
    const hex = /^#([0-9a-f]{6})$/i.exec(value);
    if (hex) {
        const n = parseInt(hex[1] ?? "0", 16);
        return { r: n >> 16, g: (n >> 8) & 255, b: n & 255, a: 1 };
    }
    const parts = (/rgba?\(([^)]+)\)/.exec(value)?.[1] ?? "").split(",").map(Number);
    expect(parts.length, `not a colour: ${value}`).toBeGreaterThanOrEqual(3);
    return { r: parts[0] ?? 0, g: parts[1] ?? 0, b: parts[2] ?? 0, a: parts[3] ?? 1 };
}

function over(top: Rgb, under: Rgb): Rgb {
    const mix = (t: number, u: number): number => t * top.a + u * (1 - top.a);
    return { r: mix(top.r, under.r), g: mix(top.g, under.g), b: mix(top.b, under.b), a: 1 };
}

function luminance({ r, g, b }: Rgb): number {
    const channel = (v: number): number => {
        const s = v / 255;
        return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
    };
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

function contrast(a: Rgb, b: Rgb): number {
    const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
    return ((light ?? 0) + 0.05) / ((dark ?? 0) + 0.05);
}

/** Each surface as it is seen: laid over the page's own background. */
const PAGE = colour(token("--af-bg"));
const SURFACES = [
    "--af-bg",
    "--af-surface-bar",
    "--af-surface",
    "--af-surface-solid",
    "--af-surface-raised",
    "--af-surface-overlay",
    "--af-toast-surface",
    "--af-card-from",
    "--af-card-to",
    "--af-node",
].map(name => ({ name, seen: over(colour(token(name)), PAGE) }));

/** The declarations of the first rule whose selector is exactly `selector`, in `file`. */
function rule(file: string, selector: string): Record<string, string> {
    const css = STYLES[`../styles/${file}`] ?? "";
    const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const found = new RegExp(`(?:^|\\})\\s*${escaped}\\s*\\{([^}]*)\\}`, "m").exec(css);
    expect(found, `no rule for ${selector} in ${file}`).not.toBeNull();
    const declarations: Record<string, string> = {};
    for (const part of (found?.[1] ?? "").split(";")) {
        const [name, ...value] = part.split(":");
        if (name?.trim() && value.length) {
            declarations[name.trim()] = value.join(":").trim();
        }
    }
    return declarations;
}

describe("a field's edge", () => {
    it("is 3:1 or more on every surface", () => {
        const line = colour(token("--af-field-line"));

        for (const { name, seen } of SURFACES) {
            expect(contrast(over(line, seen), seen), name).toBeGreaterThanOrEqual(3);
        }
    });

    it.each([
        ["dashboard-chat.css", ".af-iobar-input"],
        ["dashboard-chat.css", ".af-target-select"],
        ["chat.css", ".af-chat-sidebar-search input"],
        ["dashboard-feed.css", ".af-feed-select,\n.af-feed-search"],
        ["dashboard-models.css", ".af-models-filter"],
        ["dashboard-models.css", ".af-confirm-reason-input"],
        ["dashboard-inbox.css", ".af-inbox-note-input"],
        ["dashboard-inbox.css", ".af-inbox-words-input"],
        ["settings.css", ".af-cfg-input"],
        ["settings.css", ".af-switch"],
        ["settings.css", ".af-segment span"],
        ["avatars.css", ".af-avatar-colour"],
        ["dashboard-trends.css", ".af-chart-modes,\n.af-chart-zoom"],
    ])("is the field line in %s %s", (file, selector) => {
        expect(rule(file, selector)["border"]).toBe("1px solid var(--af-field-line)");
    });

    it("is the field line on a slider's track, in both engines", () => {
        expect(rule("cards.css", 'input[type="range"]::-webkit-slider-runnable-track')["background"]).toBe(
            "var(--af-field-line)",
        );
        expect(rule("cards.css", 'input[type="range"]::-moz-range-track')["background"]).toBe(
            "var(--af-field-line)",
        );
    });

    it.each([
        ["dashboard-chat.css", ".af-iobar-input:focus"],
        ["chat.css", ".af-chat-sidebar-search input:focus"],
        ["settings.css", ".af-cfg-input:focus"],
    ])("stays 3:1 or more when focused, in %s %s", (file, selector) => {
        const value = rule(file, selector)["border-color"] ?? "";
        const name = /var\((--af-[a-z-]+)\)/.exec(value)?.[1] ?? "";
        const edge = colour(token(name));

        for (const { name: surface, seen } of SURFACES) {
            expect(contrast(over(edge, seen), seen), `${name} on ${surface}`).toBeGreaterThanOrEqual(3);
        }
    });
});

describe("a chosen option", () => {
    it.each([
        ["dashboard-trends.css", '.af-chart-mode[aria-checked="true"]'],
        ["settings.css", ".af-segment input:checked + span"],
    ])("is filled with the primary blue and white text, in %s %s", (file, selector) => {
        const chosen = rule(file, selector);

        expect(chosen["background"]).toBe("var(--af-info-emphasis)");
        expect(chosen["color"]).toBe("var(--af-text-on-accent)");
    });

    it("stands 3:1 apart from the panel it sits on, and its words 4.5:1 from it", () => {
        const fill = colour(token("--af-info-emphasis"));
        const words = colour(token("--af-text-on-accent"));

        for (const name of ["--af-bg", "--af-surface", "--af-surface-solid", "--af-surface-overlay"]) {
            const seen = over(colour(token(name)), PAGE);
            expect(contrast(fill, seen), name).toBeGreaterThanOrEqual(3);
        }
        expect(contrast(words, fill)).toBeGreaterThanOrEqual(4.5);
    });
});
