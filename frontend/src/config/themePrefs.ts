/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Which theme this browser draws the dashboard in. A theme is a named set of
 * values for the colour tokens in `styles/base.css`, and each is light or dark.
 * That is one choice; following the system is the other: it is not a theme of
 * its own, but a rule that picks this browser's light theme or its dark one as
 * the system asks.
 *
 * A light theme can draw its header dark, in the dark theme it names, so the
 * page has a frame at the top. That is a switch of its own, kept beside the
 * theme, and a dark theme draws its header as it is.
 *
 * Kept in this browser like Settings' other choices; a stored value this
 * version does not know reads as the default. `index.html` reads the same keys
 * before the page is drawn, so the first paint is already in the chosen theme.
 */
import { safeStorage } from "../safeStorage";

/** Whether a theme is drawn light on dark or dark on light. */
export type ColourScheme = "dark" | "light";

/** A theme: its name, as `data-theme` on the page carries it, and how it is drawn. */
export interface Theme {
    /** Its name in the stylesheet's `[data-theme="…"]` block and in storage. */
    readonly name: string;
    /** What Settings calls it. */
    readonly label: string;
    /** Light or dark: what following the system matches, and the page's `color-scheme`. */
    readonly scheme: ColourScheme;
    /** For a light theme: the dark theme its header is drawn in when the header is dark. */
    readonly header?: string;
}

/** Every theme, the default first, then the rest of the dark ones, then the light ones. */
export const THEMES: readonly Theme[] = [
    { name: "navy", label: "Navy", scheme: "dark" },
    { name: "graphite", label: "Graphite", scheme: "dark" },
    { name: "black", label: "Black", scheme: "dark" },
    { name: "contrast-dark", label: "Contrast dark", scheme: "dark" },
    { name: "cloud", label: "Cloud", scheme: "light", header: "navy" },
    { name: "porcelain", label: "Porcelain", scheme: "light", header: "graphite" },
    { name: "paper", label: "Paper", scheme: "light", header: "graphite" },
    { name: "contrast-light", label: "Contrast light", scheme: "light", header: "contrast-dark" },
];

/** The choice that follows the system instead of naming a theme. */
export const FOLLOW_SYSTEM = "system";

/** Where the choice is kept: a theme's name, or `FOLLOW_SYSTEM`. */
export const THEME_KEY = "wactorz.theme";

/** Where the theme following the system draws for each scheme is kept. */
export const SYSTEM_THEME_KEYS: Readonly<Record<ColourScheme, string>> = {
    dark: "wactorz.theme.dark",
    light: "wactorz.theme.light",
};

/** Where the dark-header switch is kept: `"dark"` when on, nothing when off. */
export const HEADER_KEY = "wactorz.theme.header";

/** The theme named `name`, if there is one. */
export function themeNamed(name: string | null): Theme | undefined {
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

/** Every theme of `scheme`, in the order Settings shows them. */
export function themesOf(scheme: ColourScheme): Theme[] {
    return THEMES.filter(t => t.scheme === scheme);
}

/**
 * The theme following the system draws for `scheme`: the one kept for it, or
 * the first of that scheme where none, or one of the other scheme, was kept.
 */
export function systemTheme(scheme: ColourScheme): Theme {
    const kept = themeNamed(safeStorage.get(SYSTEM_THEME_KEYS[scheme]));
    return kept?.scheme === scheme ? kept : (themesOf(scheme)[0] ?? defaultTheme());
}

/** Keep `name` as the theme following the system draws for its scheme. */
export function setSystemTheme(name: string): void {
    const theme = themeNamed(name);
    if (theme) {
        safeStorage.set(SYSTEM_THEME_KEYS[theme.scheme], theme.name);
    }
}

/** The theme to draw for `choice`, where the system asks for dark when `prefersDark`. */
export function resolveTheme(choice: string, prefersDark: boolean): Theme {
    if (choice === FOLLOW_SYSTEM) {
        return systemTheme(prefersDark ? "dark" : "light");
    }
    return themeNamed(choice) ?? defaultTheme();
}

/** Whether a light theme draws its header dark. */
export function darkHeader(): boolean {
    return safeStorage.get(HEADER_KEY) === "dark";
}

/** Keep whether a light theme draws its header dark. */
export function setDarkHeader(on: boolean): void {
    if (on) {
        safeStorage.set(HEADER_KEY, "dark");
    } else {
        safeStorage.remove(HEADER_KEY);
    }
}

/** The dark theme the header of `theme` is drawn in, if it is drawn in another; `darkHeaderOn` is the switch. */
export function headerTheme(theme: Theme, darkHeaderOn: boolean): string | undefined {
    return darkHeaderOn && theme.scheme === "light" ? theme.header : undefined;
}
