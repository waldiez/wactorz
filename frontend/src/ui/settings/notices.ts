/**
 * SPDX-License-Identifier: Apache-2.0
 */
/** Settings → Notices: whether a notice closes by itself or stays until it is closed. */
import { noticeLife, setNoticeLife, type NoticeLife } from "../../config/noticePrefs";
import type { SettingsSection } from "../../types/settings";
import { el } from "../dom";
import { choiceGroup, settingGroup, settingRow } from "./layout";

const LIVES: readonly { value: NoticeLife; label: string }[] = [
    { value: "close", label: "Close by themselves" },
    { value: "stay", label: "Stay until closed" },
];

/** The Notices section. A change holds for the notices shown after it. */
export function noticesSection(): SettingsSection {
    return {
        key: "notices",
        label: "Notices",
        line: "How long a notice stays",
        scope: "browser",
        group: "behaviour",
        icon: "bell",
        build(): HTMLElement {
            const choice = choiceGroup("notice-life", "How long a notice stays", LIVES, noticeLife(), value =>
                setNoticeLife(value === "stay" ? "stay" : "close"),
            );
            const body = el("div", "af-settings-body");
            body.append(
                settingGroup(
                    "Notices",
                    settingRow(
                        "How long one stays",
                        "Closing by itself, a notice waits while the pointer is over it or focus is in it.",
                        choice,
                    ),
                ),
            );
            return body;
        },
    };
}
