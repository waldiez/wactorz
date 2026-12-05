/**
 * SPDX-License-Identifier: Apache-2.0
 */
/** Settings → Appearance: the theme this browser draws the dashboard in, or following the system. */
import { FOLLOW_SYSTEM, setThemeChoice, THEMES, themeChoice } from "../../config/themePrefs";
import { emit } from "../../events";
import type { SettingsSection } from "../../types/settings";
import { el } from "../dom";
import { choiceGroup, settingGroup, settingRow } from "./layout";

/** Every theme by name, then following the system. */
function choices(): { value: string; label: string }[] {
    return [
        ...THEMES.map(t => ({ value: t.name, label: t.label })),
        { value: FOLLOW_SYSTEM, label: "System" },
    ];
}

/** The Appearance section. A choice is drawn at once. */
export function appearanceSection(): SettingsSection {
    return {
        key: "appearance",
        label: "Appearance",
        line: "Light, dark, or as the system is",
        scope: "browser",
        icon: "sun-moon",
        build(): HTMLElement {
            const choice = choiceGroup("theme", "Theme", choices(), themeChoice(), value => {
                setThemeChoice(value);
                emit("af-theme-changed");
            });
            const body = el("div", "af-settings-body");
            body.append(
                settingGroup(
                    "Appearance",
                    settingRow(
                        "Theme",
                        "System follows this device's light or dark setting, and changes when it does.",
                        choice,
                    ),
                ),
            );
            return body;
        },
    };
}
