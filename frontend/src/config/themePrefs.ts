/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Which theme this browser draws the dashboard in. A theme is a named set of
 * values for the colour tokens in `styles/base.css`, and each is light or dark.
 * That is one choice; following the system is the other: it is not a theme of
 * its own, but a rule that picks a light theme or a dark one as the system asks.
 *
 * Kept in this browser like Settings' other choices; a stored value this
 * version does not know reads as the default. `index.html` reads the same key
 * before the page is drawn, so the first paint is already in the chosen theme.
 */
import { safeStorage } from "../safeStorage";

/** Whether a theme is drawn light on dark or dark on light. */
export type ColourScheme = "dark" | "light";

/** A theme: its name, as `data-theme` on the page carries it, and how it is drawn. */
export interface Theme {
    /** Its name in the stylesheet's `:root[data-theme="…"]` block and in storage. */
    readonly name: string;
    /** What Settings calls it. */
    readonly label: string;
    /** Light or dark: what following the system matches, and the page's `color-scheme`. */
    readonly scheme: ColourScheme;
}

/** Every theme, the default first. */
export const THEMES: readonly Theme[] = [
    { name: "dark", label: "Dark", scheme: "dark" },
    { name: "light", label: "Light", scheme: "light" },
];

/** The choice that follows the system instead of naming a theme. */
export const FOLLOW_SYSTEM = "system";

/** Where the choice is kept: a theme's name, or `FOLLOW_SYSTEM`. */
export const THEME_KEY = "wactorz.theme";

/** The theme named `name`, if there is one. */
function themeNamed(name: string | null): Theme | undefined {
    return THEMES.find(t => t.name === name);
}

/** The theme drawn where nothing else was chosen. */
function defaultTheme(): Theme {
    return THEMES[0] as Theme;
}

/** This browser's choice: a theme's name or `FOLLOW_SYSTEM`, the default theme where none was made. */
export function themeChoice(): string {
    const kept = safeStorage.get(THEME_KEY);
    return kept === FOLLOW_SYSTEM || themeNamed(kept) ? (kept as string) : defaultTheme().name;
}

/** Keep `choice`, a theme's name or `FOLLOW_SYSTEM`, as this browser's. */
export function setThemeChoice(choice: string): void {
    safeStorage.set(THEME_KEY, choice);
}

/** The theme following the system draws for `scheme`: the first of that scheme. */
export function themeForScheme(scheme: ColourScheme): Theme {
    return THEMES.find(t => t.scheme === scheme) ?? defaultTheme();
}

/** The theme to draw for `choice`, where the system asks for dark when `prefersDark`. */
export function resolveTheme(choice: string, prefersDark: boolean): Theme {
    if (choice === FOLLOW_SYSTEM) {
        return themeForScheme(prefersDark ? "dark" : "light");
    }
    return themeNamed(choice) ?? defaultTheme();
}
