/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Draws the page in the theme this browser chose, and keeps it there: when the
 * choice changes in Settings, and, while it follows the system, when the system
 * switches between light and dark.
 *
 * The theme is `data-theme` on the root element, which selects that theme's
 * token block in `styles/base.css`; that block sets the `color-scheme` the
 * browser's own parts (scrollbars, form controls) follow. The address bar's colour, which
 * takes a plain value, is read from the page's background token once the theme
 * is on.
 */
import { resolveTheme, themeChoice, type Theme } from "../../config/themePrefs";
import { listen } from "../../events";

/** The media query that says the system asks for dark. */
const PREFERS_DARK = "(prefers-color-scheme: dark)";

/** The system's light-or-dark query, where the browser has one. */
function systemQuery(): MediaQueryList | null {
    return typeof window.matchMedia === "function" ? window.matchMedia(PREFERS_DARK) : null;
}

/** Put `theme` on the page. */
export function applyTheme(theme: Theme): void {
    const root = document.documentElement;
    root.dataset.theme = theme.name;
    const bar = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
    const background = getComputedStyle(root).getPropertyValue("--af-bg").trim();
    if (bar && background) {
        bar.content = background;
    }
}

/** The theme this browser's choice draws now. */
export function currentTheme(): Theme {
    return resolveTheme(themeChoice(), systemQuery()?.matches ?? true);
}

/**
 * Draw the chosen theme now and again whenever the choice or the system
 * changes. Returns how to stop following.
 */
export function followTheme(): () => void {
    const redraw = (): void => applyTheme(currentTheme());
    redraw();
    const query = systemQuery();
    query?.addEventListener("change", redraw);
    const stopListening = listen("af-theme-changed", redraw);
    return () => {
        query?.removeEventListener("change", redraw);
        stopListening();
    };
}
