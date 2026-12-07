/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Settings → Theme: the theme this browser draws the dashboard in, or
 * following the system; which light and which dark theme following the system
 * picks; and whether a light theme draws its header dark.
 *
 * Each theme is a tile drawn in that theme: the tile's preview carries the
 * theme's name in `data-theme`, so the stylesheet's own block colours it, and
 * nothing here names a colour. A preview sits inside one carrying the first
 * theme's name, because every other block is laid over that one's values,
 * not over the page's.
 */
import {
    type ColourScheme,
    darkHeader,
    FOLLOW_SYSTEM,
    setDarkHeader,
    setSystemTheme,
    setThemeChoice,
    systemTheme,
    THEMES,
    themeChoice,
    themesOf,
} from "../../config/themePrefs";
import { emit } from "../../events";
import type { SettingsSection } from "../../types/settings";
import { el, named } from "../dom";
import { settingRow, settingRows, settingSwitch } from "./layout";

/** The theme every other block is laid over: a preview starts from it. */
const BASE_THEME = THEMES[0]?.name ?? "";

/** What Settings calls following the system. */
const SYSTEM_LABEL = "System";

/** A small drawing of the dashboard in theme `name`: a side bar, a heading, and two cards. */
function preview(name: string): HTMLElement {
    const base = el("span", "af-theme-base");
    base.dataset.theme = BASE_THEME;
    const face = el("span", "af-theme-face");
    face.dataset.theme = name;
    const side = el("span", "af-theme-side");
    side.append(
        el("span", "af-theme-bar af-theme-bar-accent"),
        el("span", "af-theme-bar"),
        el("span", "af-theme-bar"),
    );
    const main = el("span", "af-theme-main");
    const pick = el("span", "af-theme-card");
    pick.append(el("span", "af-theme-chip"), el("span", "af-theme-bar"));
    const states = el("span", "af-theme-card");
    states.append(
        el("span", "af-theme-dot af-theme-dot-success"),
        el("span", "af-theme-dot af-theme-dot-warning"),
        el("span", "af-theme-dot af-theme-dot-danger"),
        el("span", "af-theme-bar"),
    );
    main.append(el("span", "af-theme-bar af-theme-bar-strong"), el("span", "af-theme-bar"), pick, states);
    face.append(side, main);
    base.appendChild(face);
    return base;
}

/** One tile of the theme picker: a radio button behind a preview and the choice's name. */
function tile(
    value: string,
    label: string,
    previews: HTMLElement[],
    current: string,
    onPick: () => void,
): HTMLElement {
    const box = el("label", "af-theme-tile");
    const radio = el("input");
    radio.type = "radio";
    radio.name = "theme";
    radio.value = value;
    radio.checked = value === current;
    radio.addEventListener("change", () => {
        if (radio.checked) {
            onPick();
        }
    });
    const drawing = el("span", "af-theme-preview");
    drawing.setAttribute("aria-hidden", "true");
    drawing.append(...previews);
    box.append(radio, drawing, el("span", "af-theme-name", label));
    return box;
}

/** The previews of the System tile: the light theme it picks beside the dark one. */
function systemPreviews(): HTMLElement[] {
    return [preview(systemTheme("light").name), preview(systemTheme("dark").name)];
}

/** Keep `value` as the choice, and draw it. */
function choose(value: string): void {
    setThemeChoice(value);
    emit("af-theme-changed");
}

/**
 * The theme picker: a tile for every theme and one for following the system, as
 * one radio group, so the arrow keys move between them. Returns it with a way to
 * draw the System tile again after its picks change.
 */
function themeTiles(): { group: HTMLElement; redrawSystem: () => void } {
    const current = themeChoice();
    const group = el("div", "af-theme-tiles");
    group.setAttribute("role", "radiogroup");
    group.setAttribute("aria-label", "Theme");
    for (const theme of THEMES) {
        group.appendChild(
            tile(theme.name, theme.label, [preview(theme.name)], current, () => choose(theme.name)),
        );
    }
    const system = tile(FOLLOW_SYSTEM, SYSTEM_LABEL, systemPreviews(), current, () => choose(FOLLOW_SYSTEM));
    system.classList.add("af-theme-tile-system");
    group.appendChild(system);
    const redrawSystem = (): void => {
        system.querySelector(".af-theme-preview")?.replaceChildren(...systemPreviews());
    };
    return { group, redrawSystem };
}

/**
 * A menu of the `scheme` themes, for the one following the system picks, under
 * the word `caption`; `label` is its full name, which begins with that word.
 */
function systemPicker(scheme: ColourScheme, caption: string, label: string, picked: () => void): HTMLElement {
    const select = named(el("select", "af-cfg-input"), `system-${scheme}-theme`, label);
    for (const theme of themesOf(scheme)) {
        const option = el("option", "", theme.label);
        option.value = theme.name;
        select.appendChild(option);
    }
    select.value = systemTheme(scheme).name;
    select.addEventListener("change", () => {
        setSystemTheme(select.value);
        picked();
        emit("af-theme-changed");
    });
    const box = el("label", "af-theme-system-pick");
    box.append(el("span", "af-theme-system-caption", caption), select);
    return box;
}

/** The Theme section. A choice is drawn at once. */
export function appearanceSection(): SettingsSection {
    return {
        key: "theme",
        label: "Theme",
        line: "Light or dark, and the header's colour",
        scope: "browser",
        group: "appearance",
        icon: "sun-moon",
        build(): HTMLElement {
            const { group, redrawSystem } = themeTiles();
            const themeRow = settingRow("Theme", "Each tile shows the dashboard in that theme.", group);
            themeRow.classList.add("af-setting-row-stacked");
            const pickers = el("div", "af-theme-system-picks");
            pickers.setAttribute("role", "group");
            pickers.setAttribute("aria-label", "Following the system");
            pickers.append(
                systemPicker("light", "Light", "Light theme when following the system", redrawSystem),
                systemPicker("dark", "Dark", "Dark theme when following the system", redrawSystem),
            );
            const header = settingSwitch("dark-header", "Dark header", darkHeader(), on => {
                setDarkHeader(on);
                emit("af-theme-changed");
            });
            const body = el("div", "af-settings-body");
            body.append(
                settingRows(
                    themeRow,
                    settingRow(
                        "Following the system",
                        `${SYSTEM_LABEL} draws this light theme or this dark one, as the device is set, and changes when it does.`,
                        pickers,
                        { describes: pickers },
                    ),
                    settingRow(
                        "Dark header",
                        "With a light theme, draws the bar at the top dark. Dark themes are drawn as they are.",
                        header,
                    ),
                ),
            );
            return body;
        },
    };
}
