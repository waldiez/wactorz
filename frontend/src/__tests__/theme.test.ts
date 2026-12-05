/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Themes: the choice this browser keeps, the theme it draws (following the system
 * when asked to), Settings → Appearance, and the script in `index.html` that puts
 * the theme on the page before the first paint.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import indexHtml from "../../index.html?raw";
import {
    FOLLOW_SYSTEM,
    resolveTheme,
    setThemeChoice,
    THEME_KEY,
    THEMES,
    themeChoice,
    themeForScheme,
} from "../config/themePrefs";
import { emit } from "../events";
import { appearanceSection } from "../ui/settings/appearance";
import { dashboardSettings } from "../ui/settings/dashboardSettings";
import { applyTheme, currentTheme, followTheme } from "../ui/shell/theme";
import { allByRole, byRole } from "./queries";

/** A system light-or-dark setting the test can switch, and what listens to it. */
class FakeSystem {
    matches: boolean;
    readonly listeners = new Set<() => void>();
    constructor(dark: boolean) {
        this.matches = dark;
    }
    addEventListener(_type: "change", listener: () => void): void {
        this.listeners.add(listener);
    }
    removeEventListener(_type: "change", listener: () => void): void {
        this.listeners.delete(listener);
    }
    switchTo(dark: boolean): void {
        this.matches = dark;
        this.listeners.forEach(l => l());
    }
}

/** Stand `system` in for the browser's media query. */
function useSystem(system: FakeSystem): void {
    vi.stubGlobal("matchMedia", (query: string) => {
        expect(query).toBe("(prefers-color-scheme: dark)");
        return system as unknown as MediaQueryList;
    });
}

/** The theme the page carries. */
function drawn(): string | undefined {
    return document.documentElement.dataset.theme;
}

beforeEach(() => {
    localStorage.clear();
    document.body.innerHTML = "";
    document.head.innerHTML = "";
    delete document.documentElement.dataset.theme;
});

afterEach(() => {
    vi.unstubAllGlobals();
});

describe("the choice this browser keeps", () => {
    it("is the dark theme unless this browser chose otherwise, and reads anything unknown as that", () => {
        expect(THEMES[0]?.name).toBe("dark");
        expect(themeChoice()).toBe("dark");
        localStorage.setItem(THEME_KEY, "sepia");
        expect(themeChoice()).toBe("dark");
        setThemeChoice("light");
        expect(themeChoice()).toBe("light");
        setThemeChoice(FOLLOW_SYSTEM);
        expect(themeChoice()).toBe(FOLLOW_SYSTEM);
    });

    it("names every theme once, each light or dark, and has one of each", () => {
        const names = THEMES.map(t => t.name);
        expect(new Set(names).size).toBe(names.length);
        expect(names).not.toContain(FOLLOW_SYSTEM);
        expect(themeForScheme("dark").scheme).toBe("dark");
        expect(themeForScheme("light").scheme).toBe("light");
    });

    it("draws a named theme whatever the system says, and follows the system only when asked", () => {
        expect(resolveTheme("light", true).name).toBe("light");
        expect(resolveTheme("dark", false).name).toBe("dark");
        expect(resolveTheme(FOLLOW_SYSTEM, true).name).toBe("dark");
        expect(resolveTheme(FOLLOW_SYSTEM, false).name).toBe("light");
        expect(resolveTheme("sepia", false).name).toBe("dark");
    });
});

describe("the theme on the page", () => {
    it("puts the theme's name on the root and gives the address bar the theme's background", () => {
        document.head.innerHTML =
            '<meta name="theme-color" content="#000000">' +
            "<style>:root { --af-bg: #050818; } :root[data-theme='light'] { --af-bg: #eef1f8; }</style>";

        applyTheme(resolveTheme("light", true));

        expect(drawn()).toBe("light");
        expect(document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')?.content).toBe("#eef1f8");
    });

    it("leaves the address bar alone where the page has no colour for it", () => {
        applyTheme(resolveTheme("light", true));
        expect(drawn()).toBe("light");
    });

    it("follows the system's switches while asked to, and stops when told", () => {
        const system = new FakeSystem(true);
        useSystem(system);
        setThemeChoice(FOLLOW_SYSTEM);

        const stop = followTheme();
        expect(drawn()).toBe("dark");
        system.switchTo(false);
        expect(drawn()).toBe("light");

        stop();
        expect(system.listeners.size).toBe(0);
        system.switchTo(true);
        expect(drawn()).toBe("light");
    });

    it("keeps a named theme when the system switches", () => {
        const system = new FakeSystem(true);
        useSystem(system);
        setThemeChoice("light");

        const stop = followTheme();
        system.switchTo(true);
        expect(drawn()).toBe("light");
        stop();
    });

    it("draws again when the choice changes, until it stops following", () => {
        useSystem(new FakeSystem(false));
        const stop = followTheme();
        expect(drawn()).toBe("dark");

        setThemeChoice("light");
        emit("af-theme-changed");
        expect(drawn()).toBe("light");

        stop();
        setThemeChoice("dark");
        emit("af-theme-changed");
        expect(drawn()).toBe("light");
    });

    it("takes the system as dark where the browser cannot say", () => {
        vi.stubGlobal("matchMedia", undefined);
        setThemeChoice(FOLLOW_SYSTEM);
        expect(currentTheme().name).toBe("dark");
        followTheme()();
    });
});

describe("Settings → Appearance", () => {
    it("offers every theme and the system, shows the kept choice, and draws a new one at once", () => {
        useSystem(new FakeSystem(true));
        setThemeChoice("light");
        const stop = followTheme();
        const body = document.body.appendChild(appearanceSection().build());

        const group = byRole(body, "radiogroup", "Theme");
        expect(allByRole(group, "radio").map(r => r.parentElement?.textContent)).toEqual([
            "Dark",
            "Light",
            "System",
        ]);
        expect((byRole(group, "radio", "Light") as HTMLInputElement).checked).toBe(true);

        (byRole(group, "radio", "Dark") as HTMLInputElement).click();
        expect([themeChoice(), drawn()]).toEqual(["dark", "dark"]);
        (byRole(group, "radio", "System") as HTMLInputElement).click();
        expect([themeChoice(), drawn()]).toEqual([FOLLOW_SYSTEM, "dark"]);
        stop();
    });

    it("is a section of the dashboard's Settings, kept in this browser", () => {
        const section = appearanceSection();
        expect([section.key, section.scope]).toEqual(["appearance", "browser"]);
        const view = dashboardSettings({
            extraViews: () => [],
            haConfigured: () => false,
            tabsChanged: () => undefined,
            budget: {
                key: "budget",
                label: "Budget",
                line: "",
                scope: "server",
                build: () => document.createElement("div"),
            },
        });
        const links = allByRole(view.build(), "link").map(a => a.getAttribute("href"));
        expect(links).toContain("#/settings/appearance");
        view.release();
    });
});

describe("the theme before the first paint", () => {
    /** The inline script in index.html that reads the theme. */
    function prePaintScript(): string {
        const scripts = [...indexHtml.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1] ?? "");
        const found = scripts.find(s => s.includes("data") && s.includes(THEME_KEY));
        expect(found, "index.html reads the theme before the page is drawn").toBeDefined();
        return found ?? "";
    }

    /** Run that script as the page would, with the system dark or not. */
    function runPrePaint(systemDark: boolean): void {
        vi.stubGlobal("matchMedia", (query: string) => ({
            matches: query.includes("light") ? !systemDark : systemDark,
        }));
        new Function(prePaintScript())();
    }

    it("puts the kept theme on the page", () => {
        setThemeChoice("light");
        runPrePaint(true);
        expect(drawn()).toBe("light");
    });

    it("follows the system as the app does", () => {
        setThemeChoice(FOLLOW_SYSTEM);
        runPrePaint(false);
        expect(drawn()).toBe(resolveTheme(FOLLOW_SYSTEM, false).name);
        runPrePaint(true);
        expect(drawn()).toBe(resolveTheme(FOLLOW_SYSTEM, true).name);
    });

    it("leaves the default where nothing, or nothing usable, was kept", () => {
        runPrePaint(true);
        expect(drawn()).toBeUndefined();
        localStorage.setItem(THEME_KEY, '"><img>');
        runPrePaint(true);
        expect(drawn()).toBeUndefined();
    });
});
