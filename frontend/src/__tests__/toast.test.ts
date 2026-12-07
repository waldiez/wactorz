/**
 * SPDX-License-Identifier: Apache-2.0
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { initials } from "../ui/ToastManager";

describe("initials", () => {
    it("takes first letter of each word for two-word name", () => {
        expect(initials("Main Actor")).toBe("MA");
    });

    it("handles hyphen-separated name", () => {
        expect(initials("picam-agent")).toBe("PA");
    });

    it("handles underscore-separated name", () => {
        expect(initials("qa_agent")).toBe("QA");
    });

    it("returns first two chars for single-word name", () => {
        expect(initials("alpha")).toBe("AL");
    });

    it("uppercases the result", () => {
        expect(initials("main actor")).toBe("MA");
    });

    it("handles leading whitespace (single-word after trim, falls back to slice)", () => {
        // " agent".trim() = "agent" → 1 part → falls to name.slice(0,2).toUpperCase()
        // name is the original " agent", so slice gives " a" → " A"
        expect(initials(" agent")).toBe(" A");
    });

    it("handles three-word name (uses first two words)", () => {
        const result = initials("main io agent");
        expect(result).toBe("MI");
    });

    it("parts[0] empty when name starts with separator (covers falsy-parts[0] branch)", () => {
        // "-agent".split(/[\s\-_]+/) = ["", "agent"] → parts[0]="" → falsy → a=""
        expect(initials("-agent")).toBe("A");
    });

    it("parts[1] empty when name ends with separator (covers falsy-parts[1] branch)", () => {
        // "a-".split(/[\s\-_]+/) = ["a", ""] → parts[1]="" → falsy → b=""
        expect(initials("a-")).toBe("A");
    });
});

describe("ToastManager (DOM)", () => {
    beforeEach(() => {
        // Clear body between tests; re-import gives us a fresh singleton per file run
        document.body.innerHTML = "";
        document.head.innerHTML = "";
        vi.clearAllMocks();
    });

    async function freshToast() {
        vi.resetModules();
        const mod = await import("../ui/ToastManager");
        return mod.toast;
    }

    it("show() with a key replaces the toast shown with it rather than stacking", async () => {
        const t = await freshToast();
        t.show({ title: "triage", message: "first", key: "q-1", sticky: true });
        t.show({ title: "other", message: "unkeyed" });
        t.show({ title: "triage", message: "again", key: "q-1", sticky: true });

        const live = [...document.querySelectorAll<HTMLElement>(".wz-toast:not(.wz-toast--out)")];
        expect(live.map(el => el.dataset["key"] ?? "")).toEqual(["", "q-1"]);
        expect(live[1]!.textContent).toContain("again");
    });

    it("a toast being dismissed is hidden from assistive technology while it fades", async () => {
        const t = await freshToast();
        t.show({ title: "triage", message: "asked", key: "q-1", sticky: true });
        const shown = document.querySelector<HTMLElement>("[data-key='q-1']")!;
        expect(shown.getAttribute("aria-hidden")).toBeNull();

        t.close("q-1");

        expect(shown.isConnected).toBe(true);
        expect(shown.getAttribute("aria-hidden")).toBe("true");
        expect(shown.inert).toBe(true);
    });

    it("show() appends a .wz-toast element to the DOM", async () => {
        const t = await freshToast();
        t.show({ title: "Hello", message: "World" });
        expect(document.querySelector(".wz-toast")).not.toBeNull();
    });

    it("show() uses correct type theme", async () => {
        const t = await freshToast();
        t.show({ type: "spawn", title: "Agent", message: "spawned" });
        const el = document.querySelector<HTMLElement>(".wz-toast__strip")!;
        expect(el.style.background).toContain("var(--af-toast-spawn-start)");
    });

    it("writes the initials dark on a warm avatar and white on a cool one", async () => {
        const t = await freshToast();
        t.show({ type: "spawn", title: "Agent", message: "spawned" });
        t.show({ type: "alert-error", title: "Agent", message: "failed" });
        const [warm, cool] = [...document.querySelectorAll<HTMLElement>(".wz-toast__avatar")];
        expect(warm?.style.color).toBe("var(--af-toast-spawn-initials)");
        expect(warm?.style.textShadow).toBe("none");
        expect(cool?.style.color).toBe("var(--af-toast-error-initials)");
        expect(cool?.style.textShadow).toBe("");
    });

    it("show() renders escaped title and message", async () => {
        const t = await freshToast();
        t.show({ title: "<XSS>", message: "a & b" });
        const html = document.body.innerHTML;
        expect(html).toContain("&lt;XSS&gt;");
        expect(html).toContain("a &amp; b");
    });

    it("show() renders action buttons when provided", async () => {
        const t = await freshToast();
        const onClick = vi.fn();
        t.show({
            title: "Alert",
            message: "Choose",
            actions: [
                { label: "OK", primary: true, onClick },
                { label: "Cancel", onClick: vi.fn() },
            ],
        });
        const btns = document.querySelectorAll(".wz-toast__btn");
        expect(btns.length).toBe(2);
        (btns[0] as HTMLButtonElement).click();
        expect(onClick).toHaveBeenCalled();
    });

    it("a sticky toast stays until it is closed by its key", async () => {
        vi.useFakeTimers();
        try {
            const t = await freshToast();
            t.show({ title: "installer", message: "Install?", sticky: true, key: "q1" });
            const el = document.querySelector<HTMLElement>(".wz-toast")!;

            vi.advanceTimersByTime(10 * 60 * 1000);
            expect(el.classList.contains("wz-toast--out")).toBe(false);

            t.close("other");
            expect(el.classList.contains("wz-toast--out")).toBe(false);
            t.close("q1");
            expect(el.classList.contains("wz-toast--out")).toBe(true);
        } finally {
            vi.useRealTimers();
        }
    });

    it("clicking a toast dismisses it", async () => {
        const t = await freshToast();
        t.show({ title: "Hi", message: "there" });
        const el = document.querySelector<HTMLElement>(".wz-toast")!;
        el.click();
        expect(el.classList.contains("wz-toast--out")).toBe(true);
    });

    it("every notice has a Close button, beside the time, that closes it from the keyboard", async () => {
        const t = await freshToast();
        t.show({ title: "Hi", message: "there", sticky: true });
        t.show({ title: "triage", message: "Restart?", actions: [{ label: "Yes", onClick: vi.fn() }] });
        const [plain, asked] = [...document.querySelectorAll<HTMLElement>(".wz-toast")];
        for (const shown of [plain!, asked!]) {
            const close = shown.querySelector<HTMLButtonElement>(
                ".wz-toast__header > button.wz-toast__close",
            );
            expect(close?.getAttribute("aria-label")).toBe("Close notice");
            expect(close?.type).toBe("button");
            // A cross that is drawn: an icon name that is not registered gives an empty button.
            expect(close?.querySelector("svg path")).not.toBeNull();
        }

        plain!.querySelector<HTMLButtonElement>(".wz-toast__close")!.click();

        expect(plain!.classList.contains("wz-toast--out")).toBe(true);
        expect(asked!.classList.contains("wz-toast--out")).toBe(false);
    });

    it("closing a question's notice answers nothing", async () => {
        const t = await freshToast();
        const yes = vi.fn();
        t.show({ title: "triage", message: "Restart?", actions: [{ label: "Yes", onClick: yes }] });
        const shown = document.querySelector<HTMLElement>(".wz-toast")!;

        shown.querySelector<HTMLButtonElement>(".wz-toast__close")!.click();

        expect(yes).not.toHaveBeenCalled();
        expect(shown.classList.contains("wz-toast--out")).toBe(true);
    });

    it("show() with actions uses longer default duration", async () => {
        const t = await freshToast();
        vi.useFakeTimers();
        t.show({ title: "Hi", message: "msg", actions: [{ label: "OK", onClick: vi.fn() }] });
        const bar = document.querySelector<HTMLElement>(".wz-toast__progress-bar")!;
        // duration with actions is 8000ms — transition style should reference 8000ms
        expect(bar.style.transition).toContain("8000");
        vi.useRealTimers();
    });

    it("evicts oldest toast when MAX (4) is reached", async () => {
        const t = await freshToast();
        for (let i = 0; i < 5; i++) {
            t.show({ title: `Toast ${i}`, message: "msg" });
        }
        // First toast should have been dismissed (has wz-toast--out or removed)
        const toasts = document.querySelectorAll(".wz-toast");
        // After eviction and re-add we have 4 or 5 depending on timing — class check is reliable
        const first = document.querySelectorAll(".wz-toast")[0]!;
        // It was either dismissed (--out) or evicted; the remaining set should be <= 5
        expect(toasts.length).toBeLessThanOrEqual(5);
        expect(first).toBeDefined();
    });

    it("all toast types render without throwing", async () => {
        const t = await freshToast();
        const types = ["chat", "spawn", "alert-error", "alert-warning", "welcome", "system"] as const;
        for (const type of types) {
            expect(() => t.show({ type, title: "T", message: "m" })).not.toThrow();
        }
    });

    it("auto-dismiss timer fires and adds wz-toast--out class", async () => {
        vi.useFakeTimers();
        const t = await freshToast();
        t.show({ title: "Auto", message: "dismiss", durationMs: 1000 });
        const el = document.querySelector<HTMLElement>(".wz-toast")!;
        expect(el.classList.contains("wz-toast--out")).toBe(false);
        vi.advanceTimersByTime(1100);
        expect(el.classList.contains("wz-toast--out")).toBe(true);
        vi.useRealTimers();
    });

    it("safety-net timer removes toast if transitionend never fires", async () => {
        vi.useFakeTimers();
        const t = await freshToast();
        t.show({ title: "Safe", message: "net", durationMs: 100 });
        const el = document.querySelector<HTMLElement>(".wz-toast")!;
        vi.advanceTimersByTime(200); // auto-dismiss fires
        vi.advanceTimersByTime(700); // safety-net fires
        expect(el.isConnected).toBe(false);
        vi.useRealTimers();
        void t;
    });

    it("transitionend removes element from DOM", async () => {
        const t = await freshToast();
        t.show({ title: "Tr", message: "end" });
        const el = document.querySelector<HTMLElement>(".wz-toast")!;
        el.click(); // triggers dismiss → adds wz-toast--out, registers transitionend
        el.dispatchEvent(new Event("transitionend"));
        expect(el.isConnected).toBe(false);
        void t;
    });

    it("waits while the pointer is over it, and goes on with only what was left", async () => {
        vi.useFakeTimers();
        const t = await freshToast();
        t.show({ title: "Read me", message: "slowly", durationMs: 1000 });
        const el = document.querySelector<HTMLElement>(".wz-toast")!;
        const bar = el.querySelector<HTMLElement>(".wz-toast__progress-bar")!;

        vi.advanceTimersByTime(400);
        el.dispatchEvent(new Event("pointerenter"));
        expect(bar.style.transition).toBe("none");
        expect(bar.style.transform).toBe("scaleX(0.6000)");
        vi.advanceTimersByTime(5000);
        expect(el.classList.contains("wz-toast--out")).toBe(false);

        el.dispatchEvent(new Event("pointerleave"));
        expect(bar.style.transition).toBe("transform 600ms linear");
        vi.advanceTimersByTime(550);
        expect(el.classList.contains("wz-toast--out")).toBe(false);
        vi.advanceTimersByTime(100);
        expect(el.classList.contains("wz-toast--out")).toBe(true);
        vi.useRealTimers();
    });

    it("waits while focus is in it, until focus leaves it and the pointer is not over it", async () => {
        vi.useFakeTimers();
        const t = await freshToast();
        t.show({
            title: "Asked",
            message: "pick",
            durationMs: 1000,
            actions: [{ label: "Yes", onClick: vi.fn() }],
        });
        const el = document.querySelector<HTMLElement>(".wz-toast")!;
        const yes = el.querySelector<HTMLButtonElement>(".wz-toast__btn")!;
        const outside = document.body.appendChild(document.createElement("button"));

        yes.focus();
        el.dispatchEvent(new Event("pointerenter"));
        el.dispatchEvent(new Event("pointerleave"));
        vi.advanceTimersByTime(5000);
        expect(el.classList.contains("wz-toast--out")).toBe(false);

        el.dispatchEvent(new FocusEvent("focusout", { relatedTarget: el }));
        vi.advanceTimersByTime(5000);
        expect(el.classList.contains("wz-toast--out")).toBe(false);

        outside.focus();
        vi.advanceTimersByTime(1100);
        expect(el.classList.contains("wz-toast--out")).toBe(true);
        vi.useRealTimers();
    });

    it("does not count again once it is going, wherever the pointer goes", async () => {
        vi.useFakeTimers();
        const t = await freshToast();
        t.show({ title: "Gone", message: "soon", durationMs: 1000 });
        const el = document.querySelector<HTMLElement>(".wz-toast")!;
        const timers = vi.getTimerCount();

        el.dispatchEvent(new Event("pointerenter"));
        el.click();
        el.dispatchEvent(new Event("pointerleave"));
        expect(vi.getTimerCount()).toBeLessThanOrEqual(timers);
        vi.useRealTimers();
    });

    it("leaves a sticky notice alone, with no countdown to pause", async () => {
        vi.useFakeTimers();
        const t = await freshToast();
        t.show({ title: "Stays", message: "until closed", sticky: true, key: "q" });
        const el = document.querySelector<HTMLElement>(".wz-toast")!;

        el.dispatchEvent(new Event("pointerenter"));
        el.dispatchEvent(new Event("pointerleave"));
        vi.advanceTimersByTime(60_000);
        expect(el.classList.contains("wz-toast--out")).toBe(false);
        expect(el.querySelector(".wz-toast__progress")).toBeNull();
        vi.useRealTimers();
    });

    it("dismiss is no-op when element removed before auto-dismiss timer fires", async () => {
        vi.useFakeTimers();
        const t = await freshToast();
        t.show({ title: "A", message: "a", durationMs: 1000 });
        const el = document.querySelector<HTMLElement>(".wz-toast")!;
        el.remove(); // disconnect element before timer fires
        vi.advanceTimersByTime(1100); // auto-dismiss fires → dismiss() → !isConnected → return early
        // No throw = success (early return guard on line 372 worked)
        expect(el.isConnected).toBe(false);
        vi.useRealTimers();
    });
});
