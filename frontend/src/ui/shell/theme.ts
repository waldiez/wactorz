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
 * browser's own parts (scrollbars, form controls) follow. A dark header is
 * `data-header` on the root, naming the dark theme the header is drawn in: each
 * theme's block applies to the header under that name too. The address bar's colour, which
 * takes a plain value, is read from the page's background token once the theme
 * is on.
 */
import { darkHeader, headerTheme, resolveTheme, themeChoice, type Theme } from "../../config/themePrefs";
import { listen } from "../../events";

/** The media query that says the system asks for dark. */
const PREFERS_DARK = "(prefers-color-scheme: dark)";

/** The system's light-or-dark query, where the browser has one. */
function systemQuery(): MediaQueryList | null {
    return typeof window.matchMedia === "function" ? window.matchMedia(PREFERS_DARK) : null;
}

/** Put `theme` on the page, with its header in the dark theme `header` where one is named. */
export function applyTheme(theme: Theme, header?: string): void {
    const root = document.documentElement;
    root.dataset.theme = theme.name;
    if (header) {
        root.dataset.header = header;
    } else {
        delete root.dataset.header;
    }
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
    const redraw = (): void => {
        const theme = currentTheme();
        applyTheme(theme, headerTheme(theme, darkHeader()));
    };
    redraw();
    const query = systemQuery();
    query?.addEventListener("change", redraw);
    const stopListening = listen("af-theme-changed", redraw);
    return () => {
        query?.removeEventListener("change", redraw);
        stopListening();
    };
}
