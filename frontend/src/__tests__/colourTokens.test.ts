/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * The dashboard's colours are the tokens in `styles/base.css`, and nothing else.
 *
 * - No colour is written outside the token block: a stylesheet or a module names a
 *   token (`var(--af-…)`, `token(…)`), so a theme changes every use at once.
 * - Every token used is defined, so a misspelt name fails here rather than drawing
 *   nothing.
 * - White text sits only on a fill made to carry it (an `-emphasis` token), and every
 *   text token keeps 4.5:1 (WCAG AA) on every surface it can be drawn on. The
 *   ratios are worked out from the token block itself, translucent colours laid
 *   over what is under them as the browser does, so changing a value, or adding a
 *   theme's values, is checked the same way.
 */
import { describe, expect, it } from "vitest";

import { THEMES } from "../config/themePrefs";

// `?raw` rather than node:fs, as the other source-reading tests do.
const STYLES = import.meta.glob<string>("../styles/*.css", { query: "?raw", import: "default", eager: true });
const MODULES = import.meta.glob<string>(["../**/*.ts", "!../__tests__/**", "!../ui/avatars/**"], {
    query: "?raw",
    import: "default",
    eager: true,
});
// The avatars' modules too, for the tokens they set: their literals are art, but what
// they name must still exist.
const AVATAR_MODULES = import.meta.glob<string>("../ui/avatars/**/*.ts", {
    query: "?raw",
    import: "default",
    eager: true,
});

/**
 * Literals allowed outside the token block, each with the reason. The avatars'
 * folder is left out above: the characters' own palettes are art, not the
 * dashboard's colours.
 */
const ALLOWED: readonly { file: string; literal: string; why: string }[] = [
    {
        file: "../ui/settings/avatars.ts",
        literal: "#cb95fa",
        why: "the default of an <input type=color>, which takes a hex value and nothing else",
    },
];

const HEX = /#[0-9a-fA-F]{3,8}\b/g;
const FUNCTION = /\b(?:rgba?|hsla?)\(/g;
// A colour word on its own; joined by a hyphen it is part of a name (`cd-flash-red`, `white-space`).
const NAMED =
    /:\s*[^;{}]*?(?<![\w-])(white|black|red|green|blue|gray|grey|orange|yellow|purple|pink|silver)(?![\w-])/g;

/** `text` with its comments blanked, line breaks kept, so positions still give the line. */
function withoutComments(text: string): string {
    const blank = (m: string): string => m.replace(/[^\n]/g, " ");
    return text.replace(/\/\*[\s\S]*?\*\//g, blank).replace(/(^|[^:"'`])\/\/[^\n]*/g, blank);
}

/** The block of base.css that opens with `opening`, through its closing brace; empty if none. */
function blockAt(opening: string): string {
    const base = STYLES["../styles/base.css"] ?? "";
    const start = base.indexOf(opening);
    return start < 0 ? "" : base.slice(start, base.indexOf("}", start) + 1);
}

/** The theme whose block is the first: `:root`'s, which every other block is laid over. */
const ROOT_THEME = "navy";

/** The block of the theme `name`, from its `[data-theme="…"]` selector through its closing brace. */
function themeBlock(name: string): string {
    return blockAt(`[data-theme="${name}"]`);
}

/** The first token block of base.css: the default theme, and every token's first value. */
function tokenBlock(): string {
    return themeBlock(ROOT_THEME);
}

/** The names of the themes with a block of their own, laid over the first. */
function themeNames(): string[] {
    const base = STYLES["../styles/base.css"] ?? "";
    return [...base.matchAll(/^\[data-theme="([\w-]+)"\]/gm)]
        .map(m => m[1] ?? "")
        .filter(name => name !== ROOT_THEME);
}

/** Every token block: the dark one, then each theme's. */
function tokenBlocks(): string[] {
    return [tokenBlock(), ...themeNames().map(themeBlock)];
}

/** `text` with every token block blanked, line breaks kept. */
function withoutTokenBlocks(text: string): string {
    return tokenBlocks().reduce(
        (rest, block) => rest.replace(withoutComments(block), withoutComments(block).replace(/[^\n]/g, " ")),
        text,
    );
}

/** The `--af-` names a block sets. */
function namesIn(block: string): string[] {
    return [...block.matchAll(/(--af-[\w-]+)\s*:/g)].map(m => m[1] ?? "");
}

/** Every literal colour in `text`, with its line. */
function literals(text: string, named: boolean): { line: number; literal: string }[] {
    const found: { line: number; literal: string }[] = [];
    const at = (index: number): number => text.slice(0, index).split("\n").length;
    for (const m of text.matchAll(HEX)) {
        found.push({ line: at(m.index), literal: m[0] });
    }
    for (const m of text.matchAll(FUNCTION)) {
        found.push({ line: at(m.index), literal: m[0] });
    }
    if (named) {
        for (const m of text.matchAll(NAMED)) {
            found.push({ line: at(m.index), literal: m[1] ?? "" });
        }
    }
    return found;
}

function allowed(file: string, literal: string): boolean {
    return ALLOWED.some(a => a.file === file && a.literal.toLowerCase() === literal.toLowerCase());
}

describe("colours are tokens", () => {
    it("no stylesheet writes a colour outside the token block", () => {
        const stray: string[] = [];
        for (const [file, raw] of Object.entries(STYLES)) {
            let text = withoutComments(raw);
            if (file.endsWith("/base.css")) {
                text = withoutTokenBlocks(text);
            }
            for (const { line, literal } of literals(text, true)) {
                stray.push(`${file}:${line} ${literal}`);
            }
        }
        expect(stray).toEqual([]);
    });

    it("no module writes a colour; it names a token", () => {
        const stray: string[] = [];
        for (const [file, raw] of Object.entries(MODULES)) {
            for (const { line, literal } of literals(withoutComments(raw), false)) {
                if (!allowed(file, literal)) {
                    stray.push(`${file}:${line} ${literal}`);
                }
            }
        }
        expect(stray).toEqual([]);
    });

    it("every allowed literal is still where it is allowed", () => {
        for (const { file, literal } of ALLOWED) {
            expect(MODULES[file] ?? "", file).toContain(literal);
        }
    });

    it("no colour token's name is set anywhere else, for layout or anything", () => {
        const colours = new Set(namesIn(tokenBlock()));
        const reused: string[] = [];
        for (const [file, raw] of Object.entries(STYLES)) {
            let text = withoutComments(raw);
            if (file.endsWith("/base.css")) {
                text = withoutTokenBlocks(text);
            }
            for (const [, name] of text.matchAll(/(--af-[\w-]+)\s*:/g)) {
                if (colours.has(name ?? "")) {
                    reused.push(`${file}: ${name}`);
                }
            }
        }
        expect(reused).toEqual([]);
    });

    it("every token used is defined", () => {
        const defined = new Set([...tokenBlock().matchAll(/(--af-[\w-]+)\s*:/g)].map(m => m[1]));
        const named = (text: string): string[] =>
            [...text.matchAll(/var\((--af-[\w-]+)/g)].map(m => m[1] ?? "");
        const fromCode = (text: string): string[] =>
            [...text.matchAll(/token\(\s*["`]([\w-]+)["`]\s*\)/g)].map(m => `--af-${m[1] ?? ""}`);
        const used = new Set([
            ...Object.values(STYLES).flatMap(named),
            ...Object.values(MODULES).flatMap(t => [...named(t), ...fromCode(t)]),
        ]);
        // Tokens set per element rather than in the block: by a stylesheet's rule, or from code.
        const local = new Set([
            ...Object.values(STYLES).flatMap(t => [...t.matchAll(/(--af-[\w-]+)\s*:/g)].map(m => m[1] ?? "")),
            ...[...Object.values(MODULES), ...Object.values(AVATAR_MODULES)].flatMap(t =>
                [...t.matchAll(/setProperty\(\s*["`](--af-[\w-]+)["`]/g)].map(m => m[1] ?? ""),
            ),
        ]);
        const missing = [...used].filter(name => !defined.has(name) && !local.has(name));
        expect(missing).toEqual([]);
    });

    it("every theme Settings offers has a block, and every block is a theme Settings offers", () => {
        expect(tokenBlock()).toMatch(/^\[data-theme="navy"\]/);
        expect([ROOT_THEME, ...themeNames()].sort()).toEqual(THEMES.map(t => t.name).sort());
    });

    it("each block's colour-scheme is its theme's", () => {
        for (const theme of THEMES) {
            expect(themeBlock(theme.name), theme.name).toContain(`color-scheme: ${theme.scheme};`);
        }
    });

    it("a dark theme's block also draws a header, and a light theme's header is drawn in a dark theme", () => {
        for (const theme of THEMES) {
            if (theme.scheme === "dark") {
                const header =
                    theme.name === ROOT_THEME
                        ? "[data-header] .af-header"
                        : `[data-header="${theme.name}"] .af-header`;
                expect(themeBlock(theme.name), theme.name).toContain(header);
            } else {
                expect(THEMES.find(t => t.name === theme.header)?.scheme, theme.name).toBe("dark");
            }
        }
    });

    it("a theme sets only tokens the dark block defines, each once, and its colour-scheme", () => {
        const defined = new Set(namesIn(tokenBlock()));
        for (const name of themeNames()) {
            const names = namesIn(themeBlock(name));
            expect(
                names.filter(n => !defined.has(n)),
                name,
            ).toEqual([]);
            expect(names.length, `${name} names a token twice`).toBe(new Set(names).size);
            expect(themeBlock(name), name).toMatch(/color-scheme:\s*(light|dark);/);
        }
    });
});

type Rgba = [number, number, number, number];

/** The values a block sets, by name, as written. */
function valuesIn(block: string): [string, string][] {
    return [...block.matchAll(/(--af-[\w-]+)\s*:\s*([^;]+);/g)].map(m => [m[1] ?? "", (m[2] ?? "").trim()]);
}

/** A theme's values, the dark block's under its own, references resolved within the theme. */
function tokenValues(theme: string): Map<string, string> {
    const raw = new Map([
        ...valuesIn(tokenBlock()),
        ...(theme === ROOT_THEME ? [] : valuesIn(themeBlock(theme))),
    ]);
    const resolve = (value: string, depth = 0): string =>
        depth > 8
            ? value
            : value.replace(/var\((--af-[\w-]+)\)/g, (_, name: string) =>
                  resolve(raw.get(name) ?? "", depth + 1),
              );
    return new Map([...raw].map(([name, value]) => [name, resolve(value)]));
}

function parse(value: string): Rgba {
    const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(value);
    if (hex) {
        const h = (hex[1] ?? "").length === 3 ? [...(hex[1] ?? "")].map(c => c + c).join("") : (hex[1] ?? "");
        return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16), 1];
    }
    const fn = /^rgba?\(([\d.]+),\s*([\d.]+),\s*([\d.]+)(?:,\s*([\d.]+))?\)$/.exec(value);
    expect(fn, `a colour this test can read: ${value}`).not.toBeNull();
    return [Number(fn?.[1]), Number(fn?.[2]), Number(fn?.[3]), fn?.[4] === undefined ? 1 : Number(fn[4])];
}

/** `top` laid over the opaque `under`, as the browser composites it. */
function over(top: Rgba, under: Rgba): Rgba {
    const [r, g, b, a] = top;
    return [r * a + under[0] * (1 - a), g * a + under[1] * (1 - a), b * a + under[2] * (1 - a), 1];
}

function luminance([r, g, b]: Rgba): number {
    const channel = (c: number): number => {
        const s = c / 255;
        return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
    };
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

function contrast(a: Rgba, b: Rgba): number {
    const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
    return ((hi ?? 0) + 0.05) / ((lo ?? 0) + 0.05);
}

/** Every rule of every stylesheet: its file, selector and declarations, comments left out. */
function allRules(): { file: string; selector: string; declarations: Map<string, string> }[] {
    const found: { file: string; selector: string; declarations: Map<string, string> }[] = [];
    for (const [file, raw] of Object.entries(STYLES)) {
        for (const m of withoutComments(raw).matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
            const declarations = new Map<string, string>();
            for (const part of (m[2] ?? "").split(";")) {
                const at = part.indexOf(":");
                if (at > 0) {
                    declarations.set(part.slice(0, at).trim(), part.slice(at + 1).trim());
                }
            }
            for (const selector of (m[1] ?? "").split(",")) {
                found.push({ file, selector: selector.trim(), declarations });
            }
        }
    }
    return found;
}

/** The tokens made for words: a `color:` names one of these and nothing else. */
const TEXT_ROLE =
    /^--af-(text(-[\w-]+)?|info(-strong|-pale)?|success(-strong)?|warning(-strong)?|caution|danger(-strong)?|highlight(-strong)?|focus|neutral|count-text|toast-[\w-]+-(badge|initials))$/;

/** The states a rule can be for, which must look different from the rule without them. */
const STATE = /:hover|:active|:focus(-visible|-within)?|:checked/g;

describe("colours used for what they are for", () => {
    it("text names a token made for text, never a line's or a fill's", () => {
        const misused: string[] = [];
        for (const { file, selector, declarations } of allRules()) {
            for (const [, name] of (declarations.get("color") ?? "").matchAll(/var\((--af-[\w-]+)/g)) {
                if (!TEXT_ROLE.test(name ?? "")) {
                    misused.push(`${file}: ${selector} color: ${name}`);
                }
            }
        }
        expect(misused).toEqual([]);
    });

    it("a hovered, pressed or focused control does not look the same as at rest", () => {
        const rules = allRules();
        const at = new Map(rules.map(r => [`${r.file} ${r.selector}`, r.declarations]));
        const unchanged: string[] = [];
        for (const { file, selector, declarations } of rules) {
            const rest = selector.replace(STATE, "").trim();
            const resting = rest !== selector ? at.get(`${file} ${rest}`) : undefined;
            for (const [property, value] of declarations) {
                if (
                    resting?.get(property) === value &&
                    /color|background|border|outline|fill|stroke/.test(property)
                ) {
                    unchanged.push(`${file}: ${selector} ${property}: ${value}`);
                }
            }
        }
        expect(unchanged).toEqual([]);
    });
});

/** The tokens words are drawn in, each checked at 4.5:1. */
const TEXT = [
    "--af-text-hint",
    "--af-text-strong",
    "--af-text",
    "--af-text-muted",
    "--af-text-soft",
    "--af-text-dim",
    "--af-info",
    "--af-info-strong",
    "--af-info-pale",
    "--af-success",
    "--af-success-strong",
    "--af-warning",
    "--af-warning-strong",
    "--af-caution",
    "--af-danger",
    "--af-danger-strong",
    "--af-highlight",
    "--af-highlight-strong",
    "--af-focus",
    "--af-neutral",
];

describe.each([ROOT_THEME, ...themeNames()])("colour contrast, %s theme", theme => {
    const tokens = tokenValues(theme);
    const colour = (name: string): Rgba => parse(tokens.get(name) ?? "");
    const bg = colour("--af-bg");
    const glass = over(colour("--af-surface"), bg);
    /** Every surface text can be drawn on, each laid over what is under it. */
    const surfaces: Record<string, Rgba> = {
        page: bg,
        glass,
        bar: over(colour("--af-surface-bar"), bg),
        solid: over(colour("--af-surface-solid"), bg),
        raised: colour("--af-surface-raised"),
        overlay: over(colour("--af-surface-overlay"), bg),
        "card, lightest end": over(colour("--af-card-to"), bg),
        "Wiring node": colour("--af-node"),
        "selected, on glass": over(colour("--af-info-muted"), glass),
        "strong fill, on glass": over(colour("--af-fill-strong"), glass),
        "warning, on glass": over(colour("--af-warning-subtle"), glass),
        "danger, on glass": over(colour("--af-danger-subtle"), glass),
    };

    it.each(TEXT)("%s keeps 4.5:1 on every surface", name => {
        for (const [where, surface] of Object.entries(surfaces)) {
            const ratio = contrast(over(colour(name), surface), surface);
            expect(ratio, `${name} on ${where}`).toBeGreaterThanOrEqual(4.5);
        }
    });

    it.each([
        "--af-info-emphasis",
        "--af-info-emphasis-hover",
        "--af-warning-emphasis",
        "--af-warning-emphasis-hover",
    ])("white text keeps 4.5:1 on %s", name => {
        expect(contrast(colour("--af-text-on-accent"), colour(name))).toBeGreaterThanOrEqual(4.5);
    });

    it("a tab's count keeps 4.5:1 on its fill", () => {
        expect(contrast(colour("--af-count-text"), colour("--af-count-fill"))).toBeGreaterThanOrEqual(4.5);
    });

    it.each(["chat", "spawn", "error", "warning", "welcome", "system"])(
        "a %s notification's initials keep 4.5:1 on its avatar",
        type => {
            const initials = colour(`--af-toast-${type}-initials`);
            for (const end of ["start", "end"]) {
                const fill = colour(`--af-toast-${type}-avatar-${end}`);
                expect(contrast(initials, fill), `${type} ${end}`).toBeGreaterThanOrEqual(4.5);
            }
        },
    );

    // Marks that are not words, and must still be seen (WCAG 1.4.11): the focus ring,
    // and the critical level's marker in the feed.
    it.each(["--af-focus", "--af-critical", "--af-control", "--af-waiting-dot"])(
        "%s keeps 3:1 on every surface",
        name => {
            for (const [where, surface] of Object.entries(surfaces)) {
                expect(contrast(colour(name), surface), where).toBeGreaterThanOrEqual(3);
            }
        },
    );

    it("white text sits only on a fill made to carry it", () => {
        /** Rules that set white text, with the fill under them, outside a notification's avatar. */
        const misplaced: string[] = [];
        for (const [file, raw] of Object.entries(STYLES)) {
            for (const m of withoutComments(raw).matchAll(/([^{}]+)\{([^}]*)\}/g)) {
                const [selector, body] = [(m[1] ?? "").trim(), m[2] ?? ""];
                if (!/(^|;)\s*color:\s*var\(--af-text-on-accent\)/.test(body)) {
                    continue;
                }
                // A notification's initials sit on its avatar's gradient, set from code.
                if (selector.includes("wz-toast__avatar")) {
                    continue;
                }
                if (!/background:\s*var\(--af-[\w-]+-emphasis(-hover)?\)/.test(body)) {
                    misplaced.push(`${file}: ${selector}`);
                }
            }
        }
        expect(misplaced).toEqual([]);
    });
});

describe.each(THEMES.filter(t => t.scheme === "light").map(t => t.name))(
    "a dark header over the %s theme",
    theme => {
        const header = THEMES.find(t => t.name === theme)?.header ?? "";
        const page = tokenValues(theme);
        const own = tokenValues(header);
        const colour = (tokens: Map<string, string>, name: string): Rgba => parse(tokens.get(name) ?? "");
        // The header's bar is laid over the light page, not over its own theme's background.
        const bar = over(colour(own, "--af-surface-bar"), colour(page, "--af-bg"));

        it.each(TEXT)("%s keeps 4.5:1 on the bar", name => {
            expect(
                contrast(over(colour(own, name), bar), bar),
                `${name} in ${header}`,
            ).toBeGreaterThanOrEqual(4.5);
        });
    },
);
