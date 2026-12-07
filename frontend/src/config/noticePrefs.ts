/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * How long this browser keeps a notice up: closing by itself after a few
 * seconds, as by default, or staying until it is closed. A time limit someone
 * can turn off is what WCAG 2.2.1 asks for; pausing under the pointer or focus
 * helps those who can point or tab to a notice, and this helps everyone else.
 * Kept in this browser like Settings' other choices; a stored value this
 * version does not know reads as the default.
 */
import { safeStorage } from "../safeStorage";

/** Whether a notice closes by itself, or stays until it is closed. */
export type NoticeLife = "close" | "stay";

/** Where the choice is kept. */
export const NOTICE_LIFE_KEY = "wactorz.noticeLife";

/** This browser's choice, the default where none was made. */
export function noticeLife(): NoticeLife {
    return safeStorage.get(NOTICE_LIFE_KEY) === "stay" ? "stay" : "close";
}

/** Keep ``life`` as this browser's choice. */
export function setNoticeLife(life: NoticeLife): void {
    safeStorage.set(NOTICE_LIFE_KEY, life);
}
