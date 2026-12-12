/**
 * SPDX-License-Identifier: Apache-2.0
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { COMPACT, HeaderFit, MOVED, fitHeader } from "../ui/shell/headerFit";

/** A header that reports `need` px of content in `room` px, as a laid-out one would. */
function header(need: number, room: number): HTMLElement {
    const h = document.createElement("div");
    h.className = "af-header";
    const right = document.createElement("div");
    right.className = "af-header-right";
    h.appendChild(right);
    Object.defineProperty(h, "clientWidth", { configurable: true, get: () => room });
    // Compact needs less: as the icons alone do.
    Object.defineProperty(h, "scrollWidth", {
        configurable: true,
        get: () => (h.classList.contains(COMPACT) ? Math.min(need, room) : need),
    });
    return h;
}

/**
 * Frames run by hand: the suite's setup runs a frame callback at once, which
 * would hide whether a fit waits for the next frame.
 */
function frames(): { next: () => void } {
    let queued = new Map<number, FrameRequestCallback>();
    let id = 0;
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
        queued.set(++id, cb);
        return id;
    });
    vi.stubGlobal("cancelAnimationFrame", (frame: number) => queued.delete(frame));
    return {
        next: () => {
            const due = queued;
            queued = new Map();
            due.forEach(cb => cb(0));
        },
    };
}

/** Stands in for the browser's ResizeObserver, and remembers what it was given. */
class FakeObserver {
    static made: FakeObserver[] = [];
    observed: Element[] = [];
    disconnected = false;
    constructor(readonly callback: () => void) {
        FakeObserver.made.push(this);
    }
    observe(target: Element): void {
        this.observed.push(target);
    }
    disconnect(): void {
        this.disconnected = true;
    }
}

describe("fitHeader", () => {
    it("keeps the words when everything fits", () => {
        const h = header(900, 1000);
        fitHeader(h);
        expect(h.classList.contains(COMPACT)).toBe(false);
    });

    it("shows icons alone when the words do not fit", () => {
        const h = header(1100, 1000);
        fitHeader(h);
        expect(h.classList.contains(COMPACT)).toBe(true);
    });

    it("gives the words back once there is room again", () => {
        const h = header(1100, 1000);
        fitHeader(h);
        Object.defineProperty(h, "clientWidth", { configurable: true, get: () => 1200 });
        fitHeader(h);
        expect(h.classList.contains(COMPACT)).toBe(false);
    });
});

/**
 * A header with view buttons `keys` (the first open) and a More button, `room` px
 * wide: words take `word` px a view, icons `icon` px, and More its own 30.
 */
function viewsHeader(keys: string[], room: number, word = 90, icon = 36): HTMLElement {
    const h = document.createElement("div");
    h.className = "af-header";
    h.innerHTML = '<div class="af-header-right"><nav class="af-view-nav"></nav></div>';
    const nav = h.querySelector("nav")!;
    for (const [i, key] of keys.entries()) {
        const btn = document.createElement("button");
        btn.dataset["view"] = key;
        btn.className = i === 0 ? "af-view-btn active" : "af-view-btn";
        nav.appendChild(btn);
    }
    const more = document.createElement("button");
    more.className = "af-view-btn af-view-more";
    more.hidden = true;
    // Drawn, as a header above the phone breakpoint draws it.
    more.getClientRects = () => [{}] as unknown as DOMRectList;
    nav.appendChild(more);
    Object.defineProperty(h, "clientWidth", { configurable: true, get: () => room });
    Object.defineProperty(h, "scrollWidth", {
        configurable: true,
        get: () => {
            const shown = [...nav.querySelectorAll("[data-view]")].filter(
                b => !b.classList.contains(MOVED),
            ).length;
            const each = h.classList.contains(COMPACT) ? icon : word;
            return shown * each + (more.hidden ? 0 : 30);
        },
    });
    return h;
}

/** The views of `h` moved into More, in order. */
function moved(h: HTMLElement): string[] {
    return [...h.querySelectorAll<HTMLElement>(`.${MOVED}`)].map(b => b.dataset["view"]!);
}

describe("fitHeader with more views than room", () => {
    const keys = ["overview", "chat", "wiring", "feed", "ext-a", "ext-b"];

    it("tries icons alone before moving any view, and shows no More while they fit", () => {
        const h = viewsHeader(keys, 300);
        fitHeader(h);
        expect(h.classList.contains(COMPACT)).toBe(true);
        expect(moved(h)).toEqual([]);
        expect(h.querySelector<HTMLElement>(".af-view-more")!.hidden).toBe(true);
    });

    it("moves the last views into More, one at a time, until the rest fit", () => {
        const h = viewsHeader(keys, 160);
        fitHeader(h);
        expect(h.querySelector<HTMLElement>(".af-view-more")!.hidden).toBe(false);
        expect(moved(h)).toEqual(["feed", "ext-a", "ext-b"]);
    });

    it("never moves the view that is open", () => {
        const h = viewsHeader(keys, 160);
        h.querySelector(".active")!.classList.remove("active");
        h.querySelector("[data-view=ext-b]")!.classList.add("active");
        fitHeader(h);
        expect(moved(h)).not.toContain("ext-b");
        expect(moved(h)).toEqual(["wiring", "feed", "ext-a"]);
    });

    it("follows the tabs it holds: with fewer of them, fewer move or none", () => {
        const fewer = viewsHeader(["overview", "chat", "wiring"], 160);
        fitHeader(fewer);
        expect(moved(fewer)).toEqual([]);
    });

    it("moves nothing where More is not drawn, below the phone breakpoint", () => {
        const h = viewsHeader(keys, 160);
        h.querySelector<HTMLElement>(".af-view-more")!.getClientRects = () => [] as unknown as DOMRectList;
        fitHeader(h);
        expect(moved(h)).toEqual([]);
        expect(h.querySelector<HTMLElement>(".af-view-more")!.hidden).toBe(true);
    });

    it("keeps the Inbox, whose count says what waits, out of More", () => {
        const h = viewsHeader(["overview", "chat", "feed", "inbox", "settings"], 120);
        fitHeader(h);
        expect(moved(h)).not.toContain("inbox");
        expect(moved(h)).toEqual(["chat", "feed", "settings"]);
    });

    it("puts every view back when there is room again", () => {
        const h = viewsHeader(keys, 160);
        fitHeader(h);
        Object.defineProperty(h, "clientWidth", { configurable: true, get: () => 1000 });
        fitHeader(h);
        expect(moved(h)).toEqual([]);
        expect(h.classList.contains(COMPACT)).toBe(false);
    });
});

describe("HeaderFit", () => {
    afterEach(() => {
        vi.unstubAllGlobals();
        FakeObserver.made = [];
    });

    it("follows the header and each of its parts, and fits it again when one changes size", () => {
        vi.stubGlobal("ResizeObserver", FakeObserver);
        const frame = frames();
        const fit = new HeaderFit();
        const h = header(900, 1000);
        fit.watch(h);
        const [observer] = FakeObserver.made;
        expect(observer!.observed).toEqual([h, ...h.children]);

        Object.defineProperty(h, "clientWidth", { configurable: true, get: () => 600 });
        observer!.callback();
        // On the next frame, not inside the observer's callback.
        expect(h.classList.contains(COMPACT)).toBe(false);
        frame.next();

        expect(h.classList.contains(COMPACT)).toBe(true);
    });

    it("fits once a frame, however many changes come in it, and not after it stops", () => {
        vi.stubGlobal("ResizeObserver", FakeObserver);
        const frame = frames();
        const fit = new HeaderFit();
        const h = header(900, 1000);
        fit.watch(h);
        const fits = vi.spyOn(h.classList, "remove");
        FakeObserver.made[0]!.callback();
        FakeObserver.made[0]!.callback();
        FakeObserver.made[0]!.callback();
        frame.next();
        expect(fits).toHaveBeenCalledTimes(1);

        FakeObserver.made[0]!.callback();
        fit.stop();
        frame.next();
        expect(fits).toHaveBeenCalledTimes(1);
    });

    it("follows only the header on the page: a new one replaces the old", () => {
        vi.stubGlobal("ResizeObserver", FakeObserver);
        const fit = new HeaderFit();
        fit.watch(header(900, 1000));
        fit.watch(header(900, 1000));
        expect(FakeObserver.made.map(o => o.disconnected)).toEqual([true, false]);
        fit.stop();
        expect(FakeObserver.made[1]!.disconnected).toBe(true);
    });

    it("fits again on the window's resize where there is no ResizeObserver", () => {
        vi.stubGlobal("ResizeObserver", undefined);
        const frame = frames();
        const fit = new HeaderFit();
        const h = header(900, 1000);
        fit.watch(h);
        Object.defineProperty(h, "clientWidth", { configurable: true, get: () => 600 });
        window.dispatchEvent(new Event("resize"));
        frame.next();
        expect(h.classList.contains(COMPACT)).toBe(true);

        fit.stop();
        Object.defineProperty(h, "clientWidth", { configurable: true, get: () => 1200 });
        window.dispatchEvent(new Event("resize"));
        frame.next();
        expect(h.classList.contains(COMPACT)).toBe(true);
    });
});
