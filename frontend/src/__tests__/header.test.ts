/**
 * SPDX-License-Identifier: Apache-2.0
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

// Isolate the header from the reset popover (and the endpoint it calls).
vi.mock("../ui/shell/popovers", () => ({
    buildResetPopover: () => Object.assign(document.createElement("div"), { _resetArmed: () => {} }),
}));

import {
    buildHeader,
    buildBottomNav,
    setHaNavUrl,
    resolveHaNavUrl,
    releaseHeaderPopovers,
    releaseBottomNav,
} from "../ui/shell/header";
import { safeStorage } from "../safeStorage";

describe("buildHeader", () => {
    beforeEach(() => {
        document.body.innerHTML = "";
    });
    // Popovers hang document-level listeners; one left open answers the next test's Escape.
    afterEach(() => {
        releaseHeaderPopovers();
    });

    it("renders the logo/title, connection badge and the view tabs", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
        });
        expect(header.querySelector(".af-title")!.textContent).toBe("Wactorz");
        expect(header.querySelector(".af-conn-badge")!.classList.contains("af-conn-live")).toBe(true);
        // 7 built-in view tabs + Settings + More + the Devices link + the speaker, reset and
        // sign-out icon buttons. More, Devices and sign-out are always built and hidden
        // until needed, so all three are here whatever the window or /api/config say.
        expect(header.querySelectorAll(".af-view-btn").length).toBe(13);
    });

    it("gives each view button its words as a title, for when only its icon shows", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
        });
        for (const btn of header.querySelectorAll<HTMLElement>(".af-view-btn[data-view]")) {
            expect(btn.title).toBe(btn.querySelector(".af-view-label")!.textContent);
        }
    });

    it("ends the view buttons with a More, hidden until a view is moved into it", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
        });
        const more = header.querySelector<HTMLButtonElement>(".af-view-nav > .af-view-more")!;
        expect(more.hidden).toBe(true);
        expect(more.getAttribute("aria-label")).toBe("More views");
        expect(more.getAttribute("aria-expanded")).toBe("false");
        expect(header.querySelector(".af-view-nav")!.lastElementChild).toBe(more);
    });

    it("lists in More the views moved there, and opens the one chosen", () => {
        const onSetView = vi.fn();
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView,
            haUrl: null,
            extraViews: [],
        });
        document.body.appendChild(header);
        for (const key of ["models", "code"]) {
            header.querySelector(`[data-view=${key}]`)!.classList.add("af-view-moved");
        }
        const more = header.querySelector<HTMLButtonElement>(".af-view-more")!;
        more.hidden = false;

        more.click();

        const menu = document.getElementById(more.getAttribute("aria-controls")!)!;
        expect(menu.classList.contains("open")).toBe(true);
        expect(menu.getAttribute("aria-label")).toBe("More views");
        const items = [...menu.querySelectorAll<HTMLButtonElement>(".af-view-more-item")];
        expect(items.map(i => i.textContent)).toEqual(["Models", "Code"]);
        expect(document.activeElement).toBe(items[0]);

        items[1]!.click();

        expect(onSetView).toHaveBeenCalledWith("code");
        expect(menu.classList.contains("open")).toBe(false);
        expect(more.getAttribute("aria-expanded")).toBe("false");
        expect(document.activeElement).toBe(header.querySelector("[data-view=code]"));
    });

    it("marks the current view active (class + aria-current)", () => {
        const header = buildHeader({
            view: "feed",
            connState: "disconnected",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
        });
        const active = header.querySelector(".af-view-btn.active")!;
        expect(active.getAttribute("data-view")).toBe("feed");
        expect(active.getAttribute("aria-current")).toBe("page");
        expect(header.querySelectorAll('[aria-current="page"]').length).toBe(1);
    });

    it("routes a tab click through onSetView", () => {
        const onSetView = vi.fn();
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView,
            haUrl: null,
            extraViews: [],
        });
        header.querySelector<HTMLButtonElement>('[data-view="chat"]')!.click();
        expect(onSetView).toHaveBeenCalledWith("chat");
    });

    it("the reset icon button toggles its popover open, then closed on a second click", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
        });
        document.body.appendChild(header);
        const popoverBtn = header.querySelector<HTMLButtonElement>('[title="Clear stored state"]')!;
        // A disclosure, not a menu: no popup role is promised, and the panel it
        // controls is a group named after it.
        expect(popoverBtn.hasAttribute("aria-haspopup")).toBe(false);
        const panel = document.getElementById(popoverBtn.getAttribute("aria-controls")!)!;
        expect(panel.getAttribute("role")).toBe("group");
        expect(panel.getAttribute("aria-label")).toBe("Clear stored state");
        expect(popoverBtn.getAttribute("aria-expanded")).toBe("false");
        popoverBtn.click(); // open: toggles `.open` and positions the popover
        expect(document.querySelector("div.open")).not.toBeNull();
        expect(popoverBtn.getAttribute("aria-expanded")).toBe("true");
        popoverBtn.click(); // close: the else branch, which disarms the reset
        expect(document.querySelector("div.open")).toBeNull();
        expect(popoverBtn.getAttribute("aria-expanded")).toBe("false");
    });

    it("Escape closes an open popover and returns focus to its button", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
        });
        document.body.appendChild(header);
        const popoverBtn = header.querySelector<HTMLButtonElement>('[title="Clear stored state"]')!;
        popoverBtn.click(); // open
        expect(document.querySelector("div.open")).not.toBeNull();

        document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));

        expect(document.querySelector("div.open")).toBeNull();
        expect(popoverBtn.getAttribute("aria-expanded")).toBe("false");
        expect(document.activeElement).toBe(popoverBtn);
    });

    it("opening a popover moves focus into it, since it sits at the end of the page", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
        });
        document.body.appendChild(header);
        const resetBtn = header.querySelector<HTMLButtonElement>('[title="Clear stored state"]')!;
        // The popovers are stubbed above; give this one something to focus.
        const panel = document.getElementById(resetBtn.getAttribute("aria-controls")!)!;
        const first = document.createElement("button");
        panel.append(first, document.createElement("button"));

        resetBtn.click();

        expect(document.activeElement).toBe(first);
    });

    it("keeps the More sheet to the room above its bar, so a short window reaches every entry", () => {
        const nav = buildBottomNav({ view: "overview", onSetView: vi.fn(), haUrl: null, extraViews: [] });
        document.body.appendChild(nav);
        const sheet = nav.querySelector<HTMLElement>(".af-bottom-sheet")!;
        const bar = sheet.parentElement!;
        // A window zoomed to 400 %: the bar 140 px from the top.
        bar.getBoundingClientRect = () => ({ top: 140 }) as DOMRect;

        nav.querySelector<HTMLButtonElement>(".af-bottom-more-btn")!.click();

        expect(sheet.style.maxHeight).toBe("132px");
    });

    it("Escape closes the More sheet and returns focus to the More button", () => {
        const nav = buildBottomNav({ view: "overview", onSetView: vi.fn(), haUrl: null, extraViews: [] });
        document.body.appendChild(nav);
        const more = nav.querySelector<HTMLButtonElement>(".af-bottom-more-btn")!;
        const sheet = nav.querySelector<HTMLElement>(".af-bottom-sheet")!;
        more.click();
        expect(sheet.classList.contains("open")).toBe(true);

        document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));

        expect(sheet.classList.contains("open")).toBe(false);
        expect(more.getAttribute("aria-expanded")).toBe("false");
        expect(document.activeElement).toBe(more);
    });
});

describe("popover lifetime across nav rebuilds", () => {
    const opts = () => ({
        view: "overview" as const,
        connState: "live" as const,
        onSetView: vi.fn(),
        haUrl: null,
        extraViews: [],
    });
    const popoverCount = () => document.body.querySelectorAll("[data-af-popover]").length;

    beforeEach(() => {
        releaseHeaderPopovers();
        document.body.innerHTML = "";
    });

    it("parks its popovers on the body, outside the header", () => {
        document.body.appendChild(buildHeader(opts()));
        // this is why replacing the header alone doesn't clean them up
        expect(popoverCount()).toBeGreaterThan(0);
    });

    it("does not accumulate popovers when the header is rebuilt", () => {
        document.body.appendChild(buildHeader(opts()));
        const afterFirst = popoverCount();

        for (let i = 0; i < 3; i++) {
            releaseHeaderPopovers();
            document.body.appendChild(buildHeader(opts()));
        }

        expect(popoverCount()).toBe(afterFirst);
    });

    it("takes its document listeners back down with it", () => {
        const added = vi.spyOn(document, "addEventListener");
        const removed = vi.spyOn(document, "removeEventListener");

        document.body.appendChild(buildHeader(opts()));
        const addedClicks = added.mock.calls.filter(c => c[0] === "click").length;
        expect(addedClicks).toBeGreaterThan(0);

        releaseHeaderPopovers();
        const removedClicks = removed.mock.calls.filter(c => c[0] === "click").length;

        // every outside-click listener the header installed is accounted for
        expect(removedClicks).toBe(addedClicks);
        added.mockRestore();
        removed.mockRestore();
    });

    it("is safe to call with nothing to release", () => {
        expect(() => releaseHeaderPopovers()).not.toThrow();
        releaseHeaderPopovers();
        expect(popoverCount()).toBe(0);
    });
});

describe("Devices nav link (external HA link, no embedded client)", () => {
    it("links to the HA URL in a new tab when configured", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: "http://ha.local:8123",
            extraViews: [],
        });
        const link = header.querySelector<HTMLAnchorElement>(".af-ha-nav-link")!;
        expect(link.tagName).toBe("A");
        expect(link.getAttribute("href")).toBe("http://ha.local:8123");
        expect(link.target).toBe("_blank");
        // noreferrer as well: Home Assistant has no use for this page's address.
        expect(link.rel).toBe("noopener noreferrer");
        expect(link.style.display).not.toBe("none");
        // It is NOT a view button — it carries no data-view and never goes active.
        expect(link.hasAttribute("data-view")).toBe(false);
    });

    it("is hidden when no HA URL is configured", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
        });
        const link = header.querySelector<HTMLAnchorElement>(".af-ha-nav-link")!;
        expect(link.hasAttribute("href")).toBe(false);
        expect(link.style.display).toBe("none");
    });

    it("collapses a non-http(s) URL to '#' (no javascript: in href)", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: "javascript:alert(1)",
            extraViews: [],
        });
        expect(header.querySelector<HTMLAnchorElement>(".af-ha-nav-link")!.getAttribute("href")).toBe("#");
    });

    it("setHaNavUrl points a previously-empty link at a freshly-seeded URL", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
        });
        setHaNavUrl(header, "https://ha.example.com");
        const link = header.querySelector<HTMLAnchorElement>(".af-ha-nav-link")!;
        expect(link.getAttribute("href")).toBe("https://ha.example.com");
        expect(link.style.display).not.toBe("none");
    });

    it("rewrites the container-internal supervisor URL to the page origin (HA add-on ingress)", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: "http://supervisor/core",
            extraViews: [],
        });
        const link = header.querySelector<HTMLAnchorElement>(".af-ha-nav-link")!;
        expect(new URL(link.href).origin).toBe(window.location.origin);
        expect(link.style.display).not.toBe("none");
    });
});

describe("resolveHaNavUrl", () => {
    it("rewrites supervisor proxy URLs (any path/trailing slash) to the page origin", () => {
        expect(resolveHaNavUrl("http://supervisor/core")).toBe(window.location.origin);
        expect(resolveHaNavUrl("http://supervisor/core/")).toBe(window.location.origin);
        expect(resolveHaNavUrl("https://supervisor")).toBe(window.location.origin);
    });

    it("passes through normal URLs, invalid strings and null unchanged", () => {
        expect(resolveHaNavUrl("http://ha.local:8123")).toBe("http://ha.local:8123");
        expect(resolveHaNavUrl("not a url")).toBe("not a url");
        expect(resolveHaNavUrl(null)).toBeNull();
    });
});

describe("buildBottomNav", () => {
    beforeEach(() => {
        document.body.innerHTML = "";
    });

    it("renders the primary tabs (incl. the Devices link) plus a More button", () => {
        const nav = buildBottomNav({
            view: "overview",
            onSetView: vi.fn(),
            haUrl: "http://ha.local",
            extraViews: [],
        });
        expect(nav.querySelectorAll(".af-bottom-tab:not(.af-bottom-more-btn)").length).toBeGreaterThanOrEqual(
            4,
        );
        expect(nav.querySelector(".af-bottom-more-btn")).not.toBeNull();
        expect(nav.querySelector(".af-ha-nav-link")!.getAttribute("href")).toBe("http://ha.local");
    });

    it("a primary tab routes through onSetView", () => {
        const onSetView = vi.fn();
        const nav = buildBottomNav({ view: "overview", onSetView, haUrl: null, extraViews: [] });
        nav.querySelector<HTMLButtonElement>('[data-view="chat"]')!.click();
        expect(onSetView).toHaveBeenCalledWith("chat");
    });

    it("the More button toggles the secondary sheet open", () => {
        const nav = buildBottomNav({ view: "overview", onSetView: vi.fn(), haUrl: null, extraViews: [] });
        const more = nav.querySelector<HTMLButtonElement>(".af-bottom-more-btn")!;
        const sheet = nav.querySelector<HTMLElement>(".af-bottom-sheet")!;
        more.click();
        expect(sheet.classList.contains("open")).toBe(true);
    });

    it("puts the built-in views the bar has no room for in the More sheet, before Settings", () => {
        const nav = buildBottomNav({ view: "overview", onSetView: vi.fn(), haUrl: null, extraViews: [] });
        const sheet = nav.querySelector<HTMLElement>(".af-bottom-sheet")!;

        expect([...sheet.querySelectorAll<HTMLElement>("[data-view]")].map(b => b.dataset["view"])).toEqual([
            "wiring",
            "feed",
            "models",
            "code",
            "settings",
        ]);
        expect(nav.querySelector(':scope > [data-view="models"]')).toBeNull();
        expect(nav.querySelector(':scope > [data-view="feed"]')).toBeNull();
        expect(nav.querySelector(':scope > [data-view="inbox"]')).not.toBeNull();
    });

    it("a secondary (settings) tab routes through onSetView", () => {
        const onSetView = vi.fn();
        const nav = buildBottomNav({ view: "overview", onSetView, haUrl: null, extraViews: [] });
        nav.querySelector<HTMLButtonElement>('[data-view="settings"]')!.click();
        expect(onSetView).toHaveBeenCalledWith("settings");
    });
});

describe("the tabs this browser hides", () => {
    const hidden = new Set(["feed", "models", "devices"]);
    const shown = (root: ParentNode): string[] =>
        [...root.querySelectorAll<HTMLElement>("[data-view]")].map(b => b.dataset["view"]!);

    beforeEach(() => {
        document.body.innerHTML = "";
        releaseBottomNav();
    });
    afterEach(() => releaseHeaderPopovers());

    it("are left out of the header, the Devices link included", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: "http://ha.local",
            extraViews: [{ key: "panel-x", label: "Panel X", icon: "grid" }],
            hidden: new Set([...hidden, "panel-x"]),
        });

        expect(shown(header)).toEqual(["overview", "chat", "wiring", "code", "inbox", "settings"]);
        expect(header.querySelector(".af-ha-nav-link")).toBeNull();
    });

    it("are left out of the phone's bar and its More sheet", () => {
        const nav = buildBottomNav({
            view: "overview",
            onSetView: vi.fn(),
            haUrl: "http://ha.local",
            extraViews: [],
            hidden,
        });

        expect(shown(nav)).toEqual(["overview", "chat", "inbox", "wiring", "code", "settings"]);
        expect(nav.querySelector(".af-ha-nav-link")).toBeNull();
    });
});

describe("the order this browser keeps", () => {
    const shown = (root: ParentNode): string[] =>
        [...root.querySelectorAll<HTMLElement>("[data-view]")].map(b => b.dataset["view"]!);
    const order = ["models", "feed", "overview"];

    beforeEach(() => {
        document.body.innerHTML = "";
        releaseBottomNav();
    });
    afterEach(() => releaseHeaderPopovers());

    it("sets the header's tabs, extension ones included, with Settings still last", () => {
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [{ key: "panel-x", label: "Panel X", icon: "grid" }],
            order: ["panel-x", ...order],
        });

        expect(shown(header)).toEqual([
            "panel-x",
            "models",
            "feed",
            "overview",
            "chat",
            "wiring",
            "code",
            "inbox",
            "settings",
        ]);
    });

    it("sets the More sheet's, leaving the phone's bar as it is", () => {
        const nav = buildBottomNav({
            view: "overview",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
            order,
        });

        expect(shown(nav)).toEqual([
            "overview",
            "chat",
            "inbox",
            "models",
            "feed",
            "wiring",
            "code",
            "settings",
        ]);
    });
});

describe("bottom nav outside-click listener", () => {
    const opts = () => ({ view: "overview" as const, onSetView: vi.fn(), haUrl: null, extraViews: [] });
    const clickCount = (calls: unknown[][]) => calls.filter(c => c[0] === "click").length;

    beforeEach(() => {
        releaseBottomNav();
        document.body.innerHTML = "";
    });

    it("keeps exactly one live outside-click listener across nav rebuilds", () => {
        const added = vi.spyOn(document, "addEventListener");
        const removed = vi.spyOn(document, "removeEventListener");
        buildBottomNav(opts());
        buildBottomNav(opts()); // _rebuildNav replaces the nav with no explicit release
        buildBottomNav(opts());
        const live = clickCount(added.mock.calls) - clickCount(removed.mock.calls);
        expect(live).toBe(1);
        added.mockRestore();
        removed.mockRestore();
    });

    it("releaseBottomNav takes the listener down, and is safe with nothing to release", () => {
        const added = vi.spyOn(document, "addEventListener");
        const removed = vi.spyOn(document, "removeEventListener");
        buildBottomNav(opts());
        releaseBottomNav();
        const live = clickCount(added.mock.calls) - clickCount(removed.mock.calls);
        expect(live).toBe(0);
        expect(() => releaseBottomNav()).not.toThrow();
        added.mockRestore();
        removed.mockRestore();
    });
});

describe("the version beside the name", () => {
    afterEach(() => {
        safeStorage.remove("wactorz-version");
        document.body.innerHTML = "";
    });

    it("shows what the server said it is running", () => {
        safeStorage.set("wactorz-version", "0.6.0");

        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
        });

        const shown = header.querySelector(".af-version");
        expect(shown?.textContent).toBe("0.6.0");
    });

    it("shows nothing until the server has said", () => {
        // An empty label rather than a guess: a version the browser invented is
        // worse than none, because it is read as the answer.
        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
        });

        expect(header.querySelector(".af-version")?.textContent).toBe("");
    });

    it("names the product in full for anyone hovering it", () => {
        safeStorage.set("wactorz-version", "0.7.1");

        const header = buildHeader({
            view: "overview",
            connState: "live",
            onSetView: vi.fn(),
            haUrl: null,
            extraViews: [],
        });

        expect(header.querySelector(".af-version")?.getAttribute("title")).toBe("Wactorz 0.7.1");
    });
});
