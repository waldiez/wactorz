/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * The Code view as a person uses it: the address opens an agent's program, its
 * versions say where each came from and how it went, a version's changes can
 * be shown, and a deploy asks first (with a reason) and says what came of it.
 * A program is whatever the model wrote, so it is shown as text, never markup.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { CardDashboard } from "../ui/CardDashboard";
import { listen } from "../events";
import type { Route } from "../router";
import { toast } from "../ui/ToastManager";
import { agentKey, codeHref, versionLine } from "../ui/code/CodeView";
import { openDashboard, shownView } from "./dashboard";
import { allByRole, byRole, byTestId } from "./queries";

const SPAWNED = "async def process(agent):\n    boom()\n";
const REPAIRED = "async def process(agent):\n    pass\n";
/** Markup a model could write into a program; it must reach the page as text. */
const HOSTILE = 'async def process(agent):\n    s = "<img src=x onerror=alert(1)>"\n';

const VERSION = (version: number, code: string, over: object = {}) => ({
    version,
    code,
    sha256: `sha-${version}`,
    source: "spawn",
    at: 1_700_000_000 + version,
    error: null,
    outcome: "running",
    trusted: false,
    lines: code.split("\n").length - 1,
    ...over,
});

const COLLECTOR = {
    agent: { actorId: "id-1", name: "collector", node: "", stopped: false, description: "Collects readings" },
    versions: [
        VERSION(1, SPAWNED, { outcome: "failed" }),
        VERSION(2, REPAIRED, { source: "repair", error: "NameError: name 'boom' is not defined" }),
        VERSION(3, HOSTILE, { source: "repair", outcome: "replaced", error: "RuntimeError: <b>bad</b>" }),
    ],
    active: {
        name: "collector",
        pointer: "active",
        version: 2,
        sha256: "sha-2",
        previous: 1,
        moved_at: 1_700_000_100,
        by: "repair",
        reason: null,
    },
};

const AGENTS = [
    {
        actorId: "id-1",
        name: "collector",
        node: "",
        stopped: false,
        description: "",
        active: VERSION(2, ""),
        versions: 3,
    },
    {
        actorId: "id-2",
        name: "camera",
        node: "rpi",
        stopped: true,
        description: "",
        active: VERSION(1, ""),
        versions: 1,
    },
];

const CAMERA = {
    agent: { actorId: "id-2", name: "camera", node: "rpi", stopped: true, description: "" },
    versions: [VERSION(1, SPAWNED), VERSION(2, SPAWNED.replace("boom", "boom2"), { source: "node_repair" })],
    active: {
        ...COLLECTOR.active,
        name: "camera",
        version: 1,
        previous: 2,
        by: "dashboard",
        reason: "v2 is worse",
    },
};

/** Lines enough that two programs of them are too long to compare. */
const LONG = (tag: string) => Array.from({ length: 2100 }, (_, i) => `${tag}${i}`).join("\n");

/** A server whose list and histories are as given. */
function serverOf(listed: () => Response, histories: Record<string, object>) {
    return vi.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "POST") {
            return Response.json({ ...CAMERA, deployed: true, message: "saved" });
        }
        if (url.endsWith("/api/code-versions")) {
            return listed();
        }
        const agent = decodeURIComponent(/actors\/([^/]+)\/code-versions$/.exec(url)?.[1] ?? "");
        return agent in histories
            ? Response.json(histories[agent])
            : Response.json({ error: "no" }, { status: 404 });
    });
}

/** A server holding collector and camera; it answers deploys as `deploying` says. */
function server(
    deploying: () => Response = () => Response.json({ ...COLLECTOR, deployed: true, message: "now runs it" }),
) {
    return vi.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "POST") {
            return deploying();
        }
        if (url.endsWith("/api/code-versions")) {
            return Response.json({ agents: AGENTS });
        }
        if (url.endsWith("/api/actors/collector/code-versions")) {
            return Response.json(COLLECTOR);
        }
        if (url.endsWith("/code-versions")) {
            return Response.json({ error: "main keeps no program for it" }, { status: 404 });
        }
        return Response.json({});
    });
}

describe("the Code view's helpers", () => {
    it("names an agent on a node by its address", () => {
        expect(agentKey({ name: "camera", node: "rpi" })).toBe("camera@rpi");
        expect(agentKey({ name: "collector", node: "" })).toBe("collector");
        expect(codeHref("camera@rpi")).toBe("#/code/camera@rpi");
        expect(codeHref("")).toBe("#/code");
    });

    it("says where a version came from, and how long it is", () => {
        expect(versionLine({ source: "node_repair", at: 1_700_000_000, lines: 1 })).toMatch(
            /^Repaired on its node · .+ · 1 line$/,
        );
    });
});

describe("the Code view", () => {
    let cd: CardDashboard;
    let fetched: ReturnType<typeof server>;
    let changes: Route[];
    let heard: () => void;

    async function open(hash: string, answering = server()): Promise<void> {
        fetched = answering;
        vi.stubGlobal("fetch", fetched);
        history.replaceState(null, "", hash);
        ({ dashboard: cd } = openDashboard([]));
        await vi.waitFor(() => expect(document.querySelector(".af-code-list a")).not.toBeNull());
    }

    const pane = () => byRole(document, "region", "Program");
    const press = (name: string) => byRole(document, "button", name).click();
    const posted = () => fetched.mock.calls.filter(([, init]) => init?.method === "POST");

    beforeEach(() => {
        document.body.replaceChildren();
        localStorage.clear();
        changes = [];
        heard = listen("af-view-changed", r => changes.push(r));
    });

    afterEach(() => {
        heard();
        cd.destroy();
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    it("opens the agent the address names, beside every agent with a program", async () => {
        await open("#/code/collector");
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));

        expect(shownView()).toBe("code");
        const links = allByRole(byRole(document, "list", "Agents with a program"), "link");
        expect(links.map(a => a.getAttribute("href"))).toEqual(["#/code/collector", "#/code/camera@rpi"]);
        expect(links[0]?.getAttribute("aria-current")).toBe("page");
        expect(links[1]?.textContent).toContain("on rpi, stopped");
        expect(changes.at(-1)).toEqual({ view: "code", path: ["collector"] });
        expect(byRole(pane(), "heading", "collector")).toBeTruthy();
        expect(pane().textContent).toContain("Version 2 since");
    });

    it("shows the running program and every version, newest first, with how each went", async () => {
        await open("#/code/collector");
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));

        expect(byRole(pane(), "region", "Version 2 of collector's program").textContent).toBe(REPAIRED);
        const items = allByRole(byRole(pane(), "list", "Versions of collector's program"), "listitem");
        expect(items.map(item => item.querySelector(".af-code-version-number")?.textContent)).toEqual([
            "Version 3",
            "Version 2",
            "Version 1",
        ]);
        expect(items[1]?.textContent).toContain("Repaired on main");
        expect(items[1]?.textContent).toContain("After: NameError: name 'boom' is not defined");
        expect(items[2]?.textContent).toContain("failed again");
        // The version running has nothing to deploy.
        expect(allByRole(items[1]!, "button").map(b => b.textContent)).toEqual(["Show changes"]);
    });

    it("names each control by the words it shows, as voice control needs", async () => {
        await open("#/code/collector");
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));

        // WCAG 2.5.3: the visible words lead the accessible name.
        for (const compare of allByRole(pane(), "button").filter(b => b.textContent === "Show changes")) {
            expect(compare.getAttribute("aria-label")).toMatch(/^Show changes in version \d+$/);
        }

        press("Deploy version 1");
        const dialog = byTestId(document, "confirm-dialog");
        const keep = byRole(dialog, "checkbox", "Keep what it holds now");
        const hint = document.getElementById(keep.getAttribute("aria-describedby") ?? "");
        expect(hint?.textContent).toContain("Untick to start it afresh");
        expect(hint?.closest("label")).toBeNull();
        byTestId(dialog, "confirm-cancel").click();
    });

    it("shows a program and an error as text, never as markup", async () => {
        await open("#/code/collector");
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));

        byRole(pane(), "button", "Show changes in version 3").click();

        expect(pane().querySelector("img")).toBeNull();
        expect(pane().querySelector("b")).toBeNull();
        expect(pane().textContent).toContain('+     s = "<img src=x onerror=alert(1)>"');
        expect(pane().textContent).toContain("After: RuntimeError: <b>bad</b>");
    });

    it("shows what deploying a version would change in the one running", async () => {
        await open("#/code/collector");
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));

        const toggle = byRole(pane(), "button", "Show changes in version 1");
        toggle.click();

        const diff = byRole(pane(), "region", "What deploying version 1 changes in version 2");
        expect([...diff.querySelectorAll(".af-code-diff-line")].map(l => l.textContent)).toEqual([
            "  async def process(agent):\n",
            "-     pass\n",
            "+     boom()\n",
        ]);
        expect(byRole(pane(), "button", "Show changes in version 1").getAttribute("aria-pressed")).toBe(
            "true",
        );

        byRole(pane(), "button", "Show changes in version 1").click();
        expect(pane().textContent).not.toContain("What deploying version 1 changes");
    });

    it("asks before a deploy, with a reason, and says what came of it", async () => {
        await open("#/code/collector");
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));
        const shown = vi.spyOn(toast, "show");

        press("Deploy version 1");
        const dialog = byTestId(document, "confirm-dialog");
        expect(byTestId(dialog, "confirm-message").textContent).toContain(
            "collector runs version 1 of its program from here on",
        );
        // What it holds is kept unless the person says otherwise.
        expect((byRole(dialog, "checkbox") as HTMLInputElement).checked).toBe(true);
        (byRole(dialog, "textbox", "Reason (optional)") as HTMLTextAreaElement).value =
            " the repair is worse ";
        byTestId(dialog, "confirm-ok").click();

        await vi.waitFor(() => expect(posted()).toHaveLength(1));
        expect(posted()[0]).toEqual([
            "/api/actors/collector/code-versions/1/deploy",
            expect.objectContaining({
                method: "POST",
                body: JSON.stringify({ reason: "the repair is worse" }),
            }),
        ]);
        await vi.waitFor(() =>
            expect(shown).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Version 1 deployed", message: "now runs it" }),
            ),
        );
    });

    it("starts the agent afresh when asked not to keep what it holds", async () => {
        await open("#/code/collector");
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));

        press("Deploy version 1");
        const dialog = byTestId(document, "confirm-dialog");
        const keep = byRole(dialog, "checkbox", "Keep what it holds now") as HTMLInputElement;
        keep.checked = false;
        byTestId(dialog, "confirm-ok").click();

        await vi.waitFor(() => expect(posted()).toHaveLength(1));
        expect(posted()[0]?.[1]).toEqual(
            expect.objectContaining({ body: JSON.stringify({ keep_state: false }) }),
        );
    });

    it("says an agent on a node starts again, with nothing to choose", async () => {
        const onNode = { ...CAMERA, agent: { ...CAMERA.agent, stopped: false } };
        await open(
            "#/code/camera@rpi",
            serverOf(() => Response.json({ agents: AGENTS }), { "camera@rpi": onNode }),
        );
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));

        press("Deploy version 2");
        const dialog = byTestId(document, "confirm-dialog");

        expect(byTestId(dialog, "confirm-message").textContent).toContain(
            "camera on rpi is started again on version 2 by its node. It keeps what it saved with agent.persist",
        );
        expect(allByRole(dialog, "checkbox")).toHaveLength(0);
        byTestId(dialog, "confirm-ok").click();
        await vi.waitFor(() => expect(posted()).toHaveLength(1));
        expect(posted()[0]?.[1]).toEqual(expect.objectContaining({ body: JSON.stringify({}) }));
    });

    it("rolls back to the version the pointer left", async () => {
        await open("#/code/collector");
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));

        press("Roll back to version 1");
        byTestId(document, "confirm-ok").click();

        await vi.waitFor(() => expect(posted()).toHaveLength(1));
        expect(posted()[0]?.[0]).toBe("/api/actors/collector/code-versions/rollback");
    });

    it("does nothing when the deploy is not confirmed", async () => {
        await open("#/code/collector");
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));

        press("Deploy version 1");
        byTestId(document, "confirm-cancel").click();
        await Promise.resolve();

        expect(posted()).toHaveLength(0);
    });

    it("says a deploy that was saved but did not reach the agent as a warning", async () => {
        await open(
            "#/code/collector",
            server(() => Response.json({ ...COLLECTOR, deployed: false, message: "the node is not online" })),
        );
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));
        const shown = vi.spyOn(toast, "show");

        press("Deploy version 1");
        byTestId(document, "confirm-ok").click();

        await vi.waitFor(() =>
            expect(shown).toHaveBeenCalledWith(
                expect.objectContaining({ type: "alert-warning", title: "Version 1 saved" }),
            ),
        );
    });

    it("says the server's refusal", async () => {
        await open(
            "#/code/collector",
            server(() => Response.json({ error: "collector already runs version 1" }, { status: 409 })),
        );
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));
        const shown = vi.spyOn(toast, "show");

        press("Deploy version 1");
        byTestId(document, "confirm-ok").click();

        await vi.waitFor(() =>
            expect(shown).toHaveBeenCalledWith(
                expect.objectContaining({
                    type: "alert-error",
                    title: "Couldn't deploy version 1",
                    message: "collector already runs version 1",
                }),
            ),
        );
    });

    it("says why an agent could not be read, with the way back to the list", async () => {
        await open("#/code/ghost");

        await vi.waitFor(() => expect(pane().textContent).toContain("Could not read ghost"));
        expect(byRole(pane(), "link", "All agents").getAttribute("href")).toBe("#/code");
    });

    it("filters the list by what is typed", async () => {
        await open("#/code");

        const filter = byRole(document, "searchbox", "Filter agents") as HTMLInputElement;
        filter.value = "RPI";
        filter.dispatchEvent(new Event("input"));

        const links = allByRole(byRole(document, "list", "Agents with a program"), "link");
        expect(links.map(a => a.textContent)).toEqual([expect.stringContaining("camera")]);
        expect(pane().textContent).toContain("Choose an agent to see its program.");
    });

    it("says why the list could not be read, and when there is nothing in it", async () => {
        fetched = serverOf(() => Response.json({ error: "main is not running here" }, { status: 503 }), {});
        vi.stubGlobal("fetch", fetched);
        history.replaceState(null, "", "#/code");
        ({ dashboard: cd } = openDashboard([]));
        const agents = () => byRole(document, "list", "Agents with a program");

        await vi.waitFor(() => expect(agents().textContent).toContain("main is not running here"));

        cd.destroy();
        document.body.replaceChildren();
        fetched = serverOf(() => Response.json({ agents: [] }), {});
        vi.stubGlobal("fetch", fetched);
        ({ dashboard: cd } = openDashboard([]));
        await vi.waitFor(() =>
            expect(agents().textContent).toContain("No generated agent is running a program."),
        );
    });

    it("says no agent matches a filter that matches none", async () => {
        await open("#/code");

        const filter = byRole(document, "searchbox", "Filter agents") as HTMLInputElement;
        filter.value = "nothing-like-it";
        filter.dispatchEvent(new Event("input"));

        expect(byRole(document, "list", "Agents with a program").textContent).toBe("No agent matches.");
    });

    it("shows a stopped agent on a node, who put its version there and why", async () => {
        await open(
            "#/code/camera@rpi",
            serverOf(() => Response.json({ agents: AGENTS }), { "camera@rpi": CAMERA }),
        );
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));

        expect(pane().textContent).toContain("Runs on node rpi, stopped");
        expect(pane().textContent).toContain("put there by dashboard: v2 is worse");

        press("Roll back to version 2");
        const dialog = byTestId(document, "confirm-dialog");
        expect(byTestId(dialog, "confirm-title").textContent).toBe("Roll back to version 2?");
        expect(byTestId(dialog, "confirm-message").textContent).toContain(
            "camera on rpi is stopped. Version 2 of its program is saved",
        );
        byTestId(dialog, "confirm-ok").click();
        await vi.waitFor(() =>
            expect(posted()[0]?.[0]).toBe("/api/actors/camera%40rpi/code-versions/rollback"),
        );
    });

    it("shows what the running version changed in the one before it, and the first one whole", async () => {
        await open(
            "#/code/camera@rpi",
            serverOf(() => Response.json({ agents: AGENTS }), { "camera@rpi": CAMERA }),
        );
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));

        byRole(pane(), "button", "Show changes in version 1").click();

        expect(byRole(pane(), "region", "Version 1 is the first kept").textContent).toBe(SPAWNED);
    });

    it("says when two versions are the same, or too long to compare", async () => {
        const twins = {
            ...COLLECTOR,
            versions: [
                VERSION(1, LONG("a")),
                VERSION(2, REPAIRED),
                VERSION(3, REPAIRED),
                VERSION(4, LONG("b")),
            ],
            active: { ...COLLECTOR.active, version: 3, previous: 2 },
        };
        await open(
            "#/code/collector",
            serverOf(() => Response.json({ agents: AGENTS }), { collector: twins }),
        );
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));

        byRole(pane(), "button", "Show changes in version 3").click();
        expect(pane().textContent).toContain("The two programs are the same.");

        byRole(pane(), "button", "Show changes in version 4").click();
        expect(pane().textContent).toContain("What deploying version 4 changes in version 3");
        expect(pane().querySelector(".af-code-diff")).not.toBeNull();

        const long = { ...twins, active: { ...twins.active, version: 1, previous: null } };
        cd.destroy();
        document.body.replaceChildren();
        await open(
            "#/code/collector",
            serverOf(() => Response.json({ agents: AGENTS }), { collector: long }),
        );
        await vi.waitFor(() => expect(pane().textContent).toContain("Running program"));
        byRole(pane(), "button", "Show changes in version 4").click();
        expect(pane().textContent).toContain("These two versions are too long to compare here.");
        expect(allByRole(pane(), "button").some(b => b.textContent?.startsWith("Roll back"))).toBe(false);
    });
});
