/**
 * SPDX-License-Identifier: Apache-2.0
 */
/** Settings → Notices, and a notice that stays until it is closed when this browser asks for that. */
import { describe, it, expect, vi, beforeEach } from "vitest";

import { NOTICE_LIFE_KEY, noticeLife, setNoticeLife } from "../config/noticePrefs";
import { noticesSection } from "../ui/settings/notices";
import { byRole } from "./queries";

describe("how long a notice stays", () => {
    beforeEach(() => {
        localStorage.clear();
        document.body.innerHTML = "";
    });

    it("closes by itself unless this browser chose otherwise, and reads anything else as that", () => {
        expect(noticeLife()).toBe("close");
        localStorage.setItem(NOTICE_LIFE_KEY, "forever");
        expect(noticeLife()).toBe("close");
        setNoticeLife("stay");
        expect(noticeLife()).toBe("stay");
    });

    it("is chosen in Settings, which shows the choice kept", () => {
        setNoticeLife("stay");
        const body = document.body.appendChild(noticesSection().build());

        const group = byRole(body, "radiogroup", "How long a notice stays");
        expect((byRole(group, "radio", "Stay until closed") as HTMLInputElement).checked).toBe(true);
        (byRole(group, "radio", "Close by themselves") as HTMLInputElement).click();
        expect(noticeLife()).toBe("close");
        (byRole(group, "radio", "Stay until closed") as HTMLInputElement).click();
        expect(noticeLife()).toBe("stay");
    });

    it("keeps a notice up with no countdown once this browser chose so, until it is closed", async () => {
        vi.useFakeTimers();
        vi.resetModules();
        const { toast } = await import("../ui/ToastManager");
        setNoticeLife("stay");
        toast.show({ title: "Kept", message: "until closed", durationMs: 1000 });
        const notice = document.querySelector<HTMLElement>(".wz-toast")!;

        vi.advanceTimersByTime(60_000);
        expect(notice.classList.contains("wz-toast--out")).toBe(false);
        expect(notice.querySelector(".wz-toast__progress")).toBeNull();
        notice.click();
        expect(notice.classList.contains("wz-toast--out")).toBe(true);
        vi.useRealTimers();
    });
});
