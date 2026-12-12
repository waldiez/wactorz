/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Themes: the choices this browser keeps, the theme it draws (following the system
 * when asked to) and the header it draws dark, Settings → Theme, and the
 * script in `index.html` that puts the theme on the page before the first paint.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import indexHtml from "../../index.html?raw";
import {
    darkHeader,
    FOLLOW_SYSTEM,
    HEADER_KEY,
    headerTheme,
    resolveTheme,
    setDarkHeader,
    setSystemTheme,
    setThemeChoice,
    SYSTEM_THEME_KEYS,
    systemTheme,
    THEME_KEY,
    THEMES,
    themeChoice,
    themeNamed,
    themesOf,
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

/** The theme the page's header is drawn in, where it is not the page's. */
function header(): string | undefined {
    return document.documentElement.dataset.header;
}

/** The theme named `name`, which the test knows is there. */
function theme(name: string): (typeof THEMES)[number] {
    const found = themeNamed(name);
    expect(found, name).toBeDefined();
    return found as (typeof THEMES)[number];
}

beforeEach(() => {
    localStorage.clear();
    document.body.innerHTML = "";
    document.head.innerHTML = "";
    delete document.documentElement.dataset.theme;
    delete document.documentElement.dataset.header;
});

afterEach(() => {
    vi.unstubAllGlobals();
});

describe("the choices this browser keeps", () => {
    it("is Navy unless this browser chose otherwise, and reads anything unknown as that", () => {
        expect(THEMES[0]?.name).toBe("navy");
        expect(themeChoice()).toBe("navy");
        localStorage.setItem(THEME_KEY, "sepia");
        expect(themeChoice()).toBe("navy");
        setThemeChoice("paper");
        expect(themeChoice()).toBe("paper");
        setThemeChoice(FOLLOW_SYSTEM);
        expect(themeChoice()).toBe(FOLLOW_SYSTEM);
    });

    it("names every theme once, dark ones first, and each light one a dark theme for its header", () => {
        const names = THEMES.map(t => t.name);
        expect(new Set(names).size).toBe(names.length);
        expect(names).not.toContain(FOLLOW_SYSTEM);
        expect(THEMES.map(t => t.scheme)).toEqual(
            [...themesOf("dark"), ...themesOf("light")].map(t => t.scheme),
        );
        for (const light of themesOf("light")) {
            expect(themeNamed(light.header ?? null)?.scheme, light.name).toBe("dark");
        }
    });

    it("follows the system with Cloud and Navy until other picks are kept, and ignores a pick of the wrong kind", () => {
        expect([systemTheme("light").name, systemTheme("dark").name]).toEqual(["cloud", "navy"]);
        setSystemTheme("paper");
        setSystemTheme("black");
        expect([systemTheme("light").name, systemTheme("dark").name]).toEqual(["paper", "black"]);
        localStorage.setItem(SYSTEM_THEME_KEYS.light, "graphite");
        expect(systemTheme("light").name).toBe("cloud");
        setSystemTheme("sepia");
        expect(systemTheme("dark").name).toBe("black");
    });

    it("draws a named theme whatever the system says, and follows the system only when asked", () => {
        expect(resolveTheme("porcelain", true).name).toBe("porcelain");
        expect(resolveTheme("graphite", false).name).toBe("graphite");
        expect(resolveTheme(FOLLOW_SYSTEM, true).name).toBe("navy");
        expect(resolveTheme(FOLLOW_SYSTEM, false).name).toBe("cloud");
        expect(resolveTheme("sepia", false).name).toBe("navy");
    });

    it("draws a light theme's header dark only when the switch is on, and a dark theme's never", () => {
        expect(darkHeader()).toBe(false);
        setDarkHeader(true);
        expect([darkHeader(), localStorage.getItem(HEADER_KEY)]).toEqual([true, "dark"]);
        expect(headerTheme(theme("cloud"), true)).toBe("navy");
        expect(headerTheme(theme("paper"), true)).toBe("graphite");
        expect(headerTheme(theme("cloud"), false)).toBeUndefined();
        expect(headerTheme(theme("black"), true)).toBeUndefined();
        setDarkHeader(false);
        expect([darkHeader(), localStorage.getItem(HEADER_KEY)]).toEqual([false, null]);
    });
});

describe("the theme on the page", () => {
    it("puts the theme's name on the root and gives the address bar the theme's background", () => {
        document.head.innerHTML =
            '<meta name="theme-color" content="#000000">' +
            "<style>:root { --af-bg: #050818; } [data-theme='cloud'] { --af-bg: #eef1f8; }</style>";

        applyTheme(theme("cloud"));

        expect(drawn()).toBe("cloud");
        expect(document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')?.content).toBe("#eef1f8");
    });

    it("leaves the address bar alone where the page has no colour for it", () => {
        applyTheme(theme("cloud"));
        expect(drawn()).toBe("cloud");
    });

    it("names the header's theme on the root while there is one, and takes it off after", () => {
        applyTheme(theme("cloud"), "navy");
        expect([drawn(), header()]).toEqual(["cloud", "navy"]);
        applyTheme(theme("cloud"));
        expect(header()).toBeUndefined();
    });

    it("follows the system's switches while asked to, and stops when told", () => {
        const system = new FakeSystem(true);
        useSystem(system);
        setThemeChoice(FOLLOW_SYSTEM);
        setSystemTheme("porcelain");

        const stop = followTheme();
        expect(drawn()).toBe("navy");
        system.switchTo(false);
        expect(drawn()).toBe("porcelain");

        stop();
        expect(system.listeners.size).toBe(0);
        system.switchTo(true);
        expect(drawn()).toBe("porcelain");
    });

    it("keeps a named theme when the system switches", () => {
        const system = new FakeSystem(true);
        useSystem(system);
        setThemeChoice("paper");

        const stop = followTheme();
        system.switchTo(true);
        expect(drawn()).toBe("paper");
        stop();
    });

    it("draws the header dark with a light theme, and as it is with a dark one", () => {
        const system = new FakeSystem(false);
        useSystem(system);
        setThemeChoice(FOLLOW_SYSTEM);
        setDarkHeader(true);

        const stop = followTheme();
        expect([drawn(), header()]).toEqual(["cloud", "navy"]);
        system.switchTo(true);
        expect([drawn(), header()]).toEqual(["navy", undefined]);
        stop();
    });

    it("draws again when a choice changes, until it stops following", () => {
        useSystem(new FakeSystem(false));
        const stop = followTheme();
        expect(drawn()).toBe("navy");

        setThemeChoice("porcelain");
        emit("af-theme-changed");
        expect(drawn()).toBe("porcelain");
        setDarkHeader(true);
        emit("af-theme-changed");
        expect(header()).toBe("graphite");

        stop();
        setThemeChoice("navy");
        emit("af-theme-changed");
        expect(drawn()).toBe("porcelain");
    });

    it("takes the system as dark where the browser cannot say", () => {
        vi.stubGlobal("matchMedia", undefined);
        setThemeChoice(FOLLOW_SYSTEM);
        expect(currentTheme().name).toBe("navy");
        followTheme()();
    });
});

describe("Settings → Theme", () => {
    /** The section, drawn, with the page following the choices. */
    function open(): { body: HTMLElement; stop: () => void } {
        const stop = followTheme();
        return { body: document.body.appendChild(appearanceSection().build()), stop };
    }

    it("offers a tile for every theme and one for the system, and shows the kept choice", () => {
        useSystem(new FakeSystem(true));
        setThemeChoice("paper");
        const { body, stop } = open();

        const group = byRole(body, "radiogroup", "Theme");
        expect(allByRole(group, "radio").map(r => r.closest("label")?.textContent)).toEqual([
            ...THEMES.map(t => t.label),
            "System",
        ]);
        expect((byRole(group, "radio", "Paper") as HTMLInputElement).checked).toBe(true);
        stop();
    });

    it("draws each tile in its own theme, over the first theme's values", () => {
        useSystem(new FakeSystem(true));
        const { body, stop } = open();

        const group = byRole(body, "radiogroup", "Theme");
        const faces = (name: string): (string | undefined)[] =>
            [
                ...(byRole(group, "radio", name)
                    .closest("label")
                    ?.querySelectorAll<HTMLElement>(".af-theme-face") ?? []),
            ].map(face => {
                expect((face.parentElement as HTMLElement).dataset.theme).toBe("navy");
                return face.dataset.theme;
            });
        expect(faces("Graphite")).toEqual(["graphite"]);
        expect(faces("Contrast light")).toEqual(["contrast-light"]);
        expect(faces("System")).toEqual(["cloud", "navy"]);
        stop();
    });

    it("draws a chosen tile at once", () => {
        useSystem(new FakeSystem(true));
        const { body, stop } = open();
        const group = byRole(body, "radiogroup", "Theme");

        (byRole(group, "radio", "Porcelain") as HTMLInputElement).click();
        expect([themeChoice(), drawn()]).toEqual(["porcelain", "porcelain"]);
        (byRole(group, "radio", "System") as HTMLInputElement).click();
        expect([themeChoice(), drawn()]).toEqual([FOLLOW_SYSTEM, "navy"]);
        stop();
    });

    it("picks the system's light and dark themes, each from its own kind, and draws the pick at once", () => {
        useSystem(new FakeSystem(true));
        setThemeChoice(FOLLOW_SYSTEM);
        const { body, stop } = open();

        const dark = byRole(body, "combobox", "Dark theme when following the system") as HTMLSelectElement;
        const light = byRole(body, "combobox", "Light theme when following the system") as HTMLSelectElement;
        expect([...light.options].map(o => o.value)).toEqual(themesOf("light").map(t => t.name));
        expect([...dark.options].map(o => o.value)).toEqual(themesOf("dark").map(t => t.name));
        expect([light.value, dark.value]).toEqual(["cloud", "navy"]);

        dark.value = "black";
        dark.dispatchEvent(new Event("change"));
        light.value = "paper";
        light.dispatchEvent(new Event("change"));

        expect([systemTheme("light").name, systemTheme("dark").name, drawn()]).toEqual([
            "paper",
            "black",
            "black",
        ]);
        const system = byRole(body, "radio", "System").closest("label");
        expect(
            [...(system?.querySelectorAll<HTMLElement>(".af-theme-face") ?? [])].map(f => f.dataset.theme),
        ).toEqual(["paper", "black"]);
        stop();
    });

    it("switches the dark header on and off, kept and drawn at once", () => {
        useSystem(new FakeSystem(true));
        setThemeChoice("cloud");
        const { body, stop } = open();

        const toggle = byRole(body, "switch", "Dark header") as HTMLInputElement;
        expect(toggle.checked).toBe(false);
        toggle.click();
        expect([darkHeader(), header()]).toEqual([true, "navy"]);
        toggle.click();
        expect([darkHeader(), header()]).toEqual([false, undefined]);
        stop();
    });

    it("is a section of the dashboard's Settings, kept in this browser", () => {
        const section = appearanceSection();
        expect([section.key, section.scope, section.group]).toEqual(["theme", "browser", "appearance"]);
        const view = dashboardSettings({
            extraViews: () => [],
            haConfigured: () => false,
            tabsChanged: () => undefined,
            budget: {
                key: "budget",
                label: "Budget",
                line: "",
                scope: "server",
                group: "server",
                build: () => document.createElement("div"),
            },
        });
        const links = allByRole(view.build(), "link").map(a => a.getAttribute("href"));
        expect(links).toEqual([
            "#/settings/theme",
            "#/settings/avatars",
            "#/settings/tabs",
            "#/settings/notices",
            "#/settings/sound",
            "#/settings/budget",
        ]);
        view.release();
    });
});

describe("the theme before the first paint", () => {
    /** The inline script in index.html that reads the theme. */
    function prePaintScript(): string {
        const page = new DOMParser().parseFromString(indexHtml, "text/html");
        const scripts = Array.from(
            page.querySelectorAll("script:not([src])"),
            script => script.textContent ?? "",
        );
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
        setThemeChoice("paper");
        runPrePaint(true);
        expect(drawn()).toBe("paper");
    });

    it("follows the system as the app does, with its defaults and with picks kept", () => {
        setThemeChoice(FOLLOW_SYSTEM);
        for (const picks of [[], ["porcelain", "graphite"]]) {
            picks.forEach(setSystemTheme);
            runPrePaint(false);
            expect(drawn()).toBe(resolveTheme(FOLLOW_SYSTEM, false).name);
            runPrePaint(true);
            expect(drawn()).toBe(resolveTheme(FOLLOW_SYSTEM, true).name);
        }
    });

    it("leaves the default where nothing, or nothing usable, was kept", () => {
        runPrePaint(true);
        expect(drawn()).toBeUndefined();
        localStorage.setItem(THEME_KEY, '"><img>');
        runPrePaint(true);
        expect(drawn()).toBeUndefined();
    });
});
