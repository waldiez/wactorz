/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Inline line-icon set (Lucide-derived) for the dashboard chrome and feed.
 *
 * One stroke weight, one viewBox, drawn with ``currentColor`` so every icon
 * inherits the surrounding text colour (and the active-tab highlight) and
 * renders pixel-identically across platforms — unlike the colour emoji they
 * replace, which varied in size and style between OSes.
 *
 * Extensions register custom icons via ``registerIcon(name, svgPaths)``
 * before calling ``registerView()`` with the same icon name.
 */

// ---------------------------------------------------------------------------
// Icon registry
// ---------------------------------------------------------------------------

/** Icon identifier — any string registered via ``registerIcon``. */
export type IconName = string;

const _paths = new Map<string, string>();

/** SVG shapes an icon may be built from. Anything else — `<script>`,
 *  `<foreignObject>`, `<image>`, `<use>` — is dropped. */
const SHAPE_TAGS = new Set(["g", "path", "circle", "ellipse", "rect", "line", "polyline", "polygon"]);

/** Attributes those shapes may carry. Event handlers and every `href` variant
 *  are absent by construction rather than by blocklist. */
const SHAPE_ATTRS = new Set([
    "d",
    "cx",
    "cy",
    "r",
    "rx",
    "ry",
    "x",
    "y",
    "x1",
    "y1",
    "x2",
    "y2",
    "width",
    "height",
    "points",
    "transform",
    "opacity",
    "fill",
    "fill-rule",
    "clip-rule",
    "stroke",
    "stroke-width",
    "stroke-linecap",
    "stroke-linejoin",
]);

/** Drop every element and attribute outside the allow-lists, in place. */
function prune(parent: Element): void {
    for (const child of [...parent.children]) {
        if (!SHAPE_TAGS.has(child.tagName.toLowerCase())) {
            child.remove();
            continue;
        }
        for (const attr of [...child.attributes]) {
            if (!SHAPE_ATTRS.has(attr.name.toLowerCase())) {
                child.removeAttribute(attr.name);
            }
        }
        prune(child);
    }
}

/** Register a custom icon so ``iconMarkup(name)`` renders it.
 *
 * The markup is reduced to shapes at registration, not at render: it is stored
 * once and drawn many times, and `iconMarkup` interpolates it straight into
 * `innerHTML`. Extensions supply this string, so without the reduction an icon
 * could carry `<foreignObject><img src=x onerror=…>` and run script wherever
 * the icon appears — which is the header, the nav and every card.
 *
 * Parsing happens inside a `<template>`, whose content is inert: nothing
 * executes and no resource is fetched while the markup is being inspected.
 */
export function registerIcon(name: string, svgPaths: string): void {
    const tpl = document.createElement("template");
    tpl.innerHTML = `<svg>${svgPaths}</svg>`;
    const svg = tpl.content.querySelector("svg");
    if (!svg) {
        return;
    }
    prune(svg);
    _paths.set(name, svg.innerHTML);
}

/** Register a custom icon from a whole SVG file's text, as a package ships one.
 *
 * Only the shapes inside the file's `<svg>` are kept, through ``registerIcon``;
 * the file's own `viewBox`, size and stroke give way to the dashboard's, so the
 * icon is drawn on the same 24 by 24 grid as every other. A file with no `<svg>`
 * registers nothing to draw, which ``iconMarkup`` answers with an empty string.
 */
export function registerIconFile(name: string, svgFile: string): void {
    const tpl = document.createElement("template");
    tpl.innerHTML = svgFile;
    registerIcon(name, tpl.content.querySelector("svg")?.innerHTML ?? "");
}

/** Markup for an inline icon at `size` px (default 16). Inherits `currentColor`. */
export function iconMarkup(name: IconName, size = 16): string {
    const paths = _paths.get(name);
    if (!paths) {
        return "";
    }
    return (
        `<svg class="af-icon" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" ` +
        `stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" ` +
        `aria-hidden="true">${paths}</svg>`
    );
}

// ---------------------------------------------------------------------------
// Built-in icons (pre-registered)
// ---------------------------------------------------------------------------

registerIcon(
    "grid",
    '<rect width="7" height="7" x="3" y="3" rx="1"/><rect width="7" height="7" x="14" y="3" rx="1"/><rect width="7" height="7" x="14" y="14" rx="1"/><rect width="7" height="7" x="3" y="14" rx="1"/>',
);
registerIcon(
    "wiring",
    '<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="12" r="2.5"/><circle cx="6" cy="18" r="2.5"/><path d="M8.5 6h3a3 3 0 0 1 3 3v.5"/><path d="M8.5 18h3a3 3 0 0 0 3-3v-.5"/>',
);
registerIcon(
    "list",
    '<line x1="3" x2="21" y1="6" y2="6"/><line x1="3" x2="21" y1="12" y2="12"/><line x1="3" x2="21" y1="18" y2="18"/>',
);
registerIcon("chat", '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>');
registerIcon(
    "models",
    '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>',
);
registerIcon("code", '<polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/>');
registerIcon(
    "inbox",
    '<polyline points="22 12 16 12 14 15 10 15 8 12 2 12"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
);
registerIcon(
    "home",
    '<path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
);
registerIcon(
    "settings",
    '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>',
);
registerIcon(
    "volume",
    '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/>',
);
registerIcon(
    "volume-off",
    '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="22" x2="16" y1="9" y2="15"/><line x1="16" x2="22" y1="9" y2="15"/>',
);
registerIcon("volume-none", '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>');
registerIcon("chevron-up", '<path d="m18 15-6-6-6 6"/>');
registerIcon("chevron-down", '<path d="m6 9 6 6 6-6"/>');
registerIcon("chevron-left", '<path d="m15 18-6-6 6-6"/>');
registerIcon("chevron-right", '<path d="m9 18 6-6-6-6"/>');
registerIcon("x", '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>');
registerIcon(
    "wallet",
    '<path d="M19 7V4a1 1 0 0 0-1-1H5a2 2 0 0 0 0 4h15a1 1 0 0 1 1 1v4h-3a2 2 0 0 0 0 4h3a1 1 0 0 0 1-1v-2a1 1 0 0 0-1-1"/><path d="M3 5v14a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1v-4"/>',
);
registerIcon(
    "panels",
    '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M3 9h18"/><path d="M9 21V9"/>',
);
registerIcon(
    "fit",
    '<path d="M8 3H5a2 2 0 0 0-2 2v3"/><path d="M21 8V5a2 2 0 0 0-2-2h-3"/><path d="M3 16v3a2 2 0 0 0 2 2h3"/><path d="M16 21h3a2 2 0 0 0 2-2v-3"/>',
);
registerIcon(
    "bell",
    '<path d="M10.268 21a2 2 0 0 0 3.464 0"/><path d="M3.262 15.326A1 1 0 0 0 4 17h16a1 1 0 0 0 .74-1.673C19.41 13.956 18 12.499 18 8A6 6 0 0 0 6 8c0 4.499-1.411 5.956-2.738 7.326"/>',
);
registerIcon(
    "sun-moon",
    '<path d="M12 8a2.83 2.83 0 0 0 4 4 4 4 0 1 1-4-4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.9 4.9 1.4 1.4"/><path d="m17.7 17.7 1.4 1.4"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.3 17.7-1.4 1.4"/><path d="m19.1 4.9-1.4 1.4"/>',
);
registerIcon("reset", '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>');
registerIcon(
    "more",
    '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>',
);
registerIcon("zap", '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>');
registerIcon(
    "heart",
    '<path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/>',
);
registerIcon(
    "alertCircle",
    '<circle cx="12" cy="12" r="10"/><line x1="12" x2="12" y1="8" y2="12"/><line x1="12" x2="12.01" y1="16" y2="16"/>',
);
registerIcon(
    "alertTriangle",
    '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
);
registerIcon("square", '<rect width="18" height="18" x="3" y="3" rx="2"/>');
registerIcon(
    "smile",
    '<circle cx="12" cy="12" r="10"/><path d="M8 14s1.5 2 4 2 4-2 4-2"/><line x1="9" x2="9.01" y1="9" y2="9"/><line x1="15" x2="15.01" y1="9" y2="9"/>',
);
registerIcon("activity", '<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>');
registerIcon(
    "flag",
    '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><line x1="4" x2="4" y1="22" y2="15"/>',
);
registerIcon(
    "paperclip",
    '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
);
registerIcon(
    "file",
    '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v6h6"/>',
);
registerIcon(
    "sign-out",
    '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" x2="9" y1="12" y2="12"/>',
);
