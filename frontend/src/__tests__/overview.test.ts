/**
 * SPDX-License-Identifier: Apache-2.0
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { OverviewView, type OverviewHost } from "../ui/overview/overview";
import { BLOCKED_PACKAGES_KEY } from "../config/keys";
import type { AgentInfo, RemoteNode } from "../types/agent";
import type { StatCardData, AgentAction } from "../ui/overview/cards";
import { byRole } from "./queries";
import type { TrendKind } from "../ui/overview/trendPanel";

function agent(name: string, over: Partial<AgentInfo> = {}): AgentInfo {
    return { id: name, name, state: "running", protected: false, ...over };
}

/** A host whose agents and nodes a test changes, as the store would. */
interface FakeOverviewHost extends OverviewHost {
    readonly agents: Map<string, AgentInfo>;
    readonly remoteNodes: Map<string, RemoteNode>;
}

function makeHost(agents: AgentInfo[] = [agent("main"), agent("worker")]): FakeOverviewHost {
    const map = new Map(agents.map(a => [a.id, a]));
    const statData = (): StatCardData => ({
        agents: [...map.values()],
        totalMessages: 0,
        totalCostUsd: 0,
        feedCount: 0,
        costLimit: null,
    });
    return {
        root: document.createElement("div"),
        agents: map,
        lastHb: new Map(),
        remoteNodes: new Map(),
        removingIds: new Set(),
        label: a => a.name,
        hostStats: () => [10, 512, 1024],
        statData,
        onChat: vi.fn<(name: string) => void>(),
        onCommand: vi.fn<(id: string, action: AgentAction, btn: HTMLButtonElement) => void>(),
        agentTrend: () => undefined,
        nodeTrend: () => undefined,
        onOpenTrend: vi.fn<(kind: TrendKind, name: string) => void>(),
        onRemoveNode: vi.fn<(name: string, btn: HTMLButtonElement) => void>(),
    };
}

function mount(host: OverviewHost): OverviewView {
    const view = new OverviewView(host);
    host.root.appendChild(view.build());
    document.body.appendChild(host.root);
    return view;
}

describe("OverviewView.build", () => {
    beforeEach(() => {
        document.body.innerHTML = "";
    });

    it("renders host bar, stat cards, wactor cards and nodes", () => {
        const host = makeHost();
        mount(host);
        expect(host.root.querySelector("#af-host-bar")).not.toBeNull();
        expect(host.root.querySelectorAll("#af-stats-grid .af-stat-card").length).toBe(4);
        expect(host.root.querySelectorAll("#af-wactor-cards [data-id]").length).toBe(2);
        expect(host.root.querySelector("#af-node-list .af-node-name")!.textContent).toBe("local");
    });

    it("wires card Chat → host.onChat", () => {
        const host = makeHost([agent("worker")]);
        mount(host);
        host.root.querySelector<HTMLButtonElement>("#af-wactor-cards .af-chat-btn")!.click();
        expect(host.onChat).toHaveBeenCalledWith("worker");
    });
});

describe("OverviewView.renderCards", () => {
    beforeEach(() => {
        document.body.innerHTML = "";
    });

    it("adds cards for new agents and removes cards for gone ones", () => {
        const host = makeHost([agent("worker")]);
        const view = mount(host);
        expect(host.root.querySelectorAll("#af-wactor-cards [data-id]").length).toBe(1);

        host.agents.set("extra", agent("extra"));
        view.renderCards();
        expect(host.root.querySelectorAll("#af-wactor-cards [data-id]").length).toBe(2);

        host.agents.delete("worker");
        view.renderCards();
        const ids = [...host.root.querySelectorAll<HTMLElement>("#af-wactor-cards [data-id]")].map(
            e => e.dataset["id"],
        );
        expect(ids).toEqual(["extra"]);
    });
});

describe("OverviewView.patchCard", () => {
    beforeEach(() => {
        document.body.innerHTML = "";
    });

    it("updates an existing card's state in place", () => {
        const host = makeHost([agent("worker", { state: "running" })]);
        const view = mount(host);
        host.agents.set("worker", agent("worker", { state: "stopped" }));
        view.patchCard(host.agents.get("worker")!);
        const card = host.root.querySelector<HTMLElement>('[data-id="worker"]')!;
        expect(card.querySelector(".af-card-state-label")!.textContent).toBe("stopped");
    });

    it("skips agents currently being removed", () => {
        const host = makeHost([agent("worker")]);
        const view = mount(host);
        host.removingIds.add("worker");
        const before = host.root.querySelector('[data-id="worker"]')!.outerHTML;
        view.patchCard(agent("worker", { state: "stopped" }));
        expect(host.root.querySelector('[data-id="worker"]')!.outerHTML).toBe(before);
    });
});

describe("OverviewView.renderNodes", () => {
    beforeEach(() => {
        document.body.innerHTML = "";
    });

    it("renders the local node plus remote nodes with online/offline pills", () => {
        const host = makeHost([agent("worker")]);
        host.remoteNodes.set("rpi", { agents: ["edge"], lastSeen: Date.now() });
        host.remoteNodes.set("old", { agents: [], lastSeen: Date.now() - 200_000 });
        mount(host);
        const list = host.root.querySelector<HTMLElement>("#af-node-list")!;
        expect(list.textContent).toContain("rpi");
        const pills = [...list.querySelectorAll(".af-node-pill")].map(p => p.textContent);
        expect(pills).toContain("online"); // local + rpi
        expect(pills).toContain("offline"); // stale "old"
    });

    it("keeps remote-runner agents out of the local node's agent list", () => {
        const host = makeHost([agent("main"), agent("cpu-monitor", { node: "rpi-new" })]);
        host.remoteNodes.set("rpi-new", { agents: ["cpu-monitor"], lastSeen: Date.now() });
        mount(host);
        const list = host.root.querySelector<HTMLElement>("#af-node-list")!;
        const localMeta = list.querySelector(".af-node-meta")!.textContent!;
        expect(localMeta).toContain("main");
        expect(localMeta).not.toContain("cpu-monitor");
    });

    // Node and agent names arrive from untrusted MQTT topics — they must never be
    // parsed as HTML (XSS). textContent rendering means the payload becomes inert text.
    it("does not inject HTML from a malicious remote-node name", () => {
        const host = makeHost([agent("worker")]);
        const payload = `<img src=x onerror="window.__pwned = 1">`;
        host.remoteNodes.set(payload, { agents: ["edge"], lastSeen: Date.now() });
        mount(host);
        const list = host.root.querySelector<HTMLElement>("#af-node-list")!;
        expect(list.querySelector("img")).toBeNull(); // not parsed into real DOM
        const names = [...list.querySelectorAll(".af-node-name")].map(n => n.textContent);
        expect(names).toContain(payload); // rendered verbatim as text
    });

    it("does not inject HTML from a malicious agent name in a remote node's list", () => {
        const host = makeHost([agent("worker")]);
        const payload = `<script>window.__pwned = 1</script>`;
        host.remoteNodes.set("rpi", { agents: [payload], lastSeen: Date.now() });
        mount(host);
        const list = host.root.querySelector<HTMLElement>("#af-node-list")!;
        expect(list.querySelector("script")).toBeNull();
        expect(list.textContent).toContain(payload);
    });

    it("does not inject HTML from a malicious local agent name", () => {
        const payload = `<img src=x onerror="window.__pwned = 1">`;
        const host = makeHost([agent(payload)]);
        mount(host);
        const list = host.root.querySelector<HTMLElement>("#af-node-list")!;
        expect(list.querySelector("img")).toBeNull();
        expect(list.querySelector(".af-node-meta")!.textContent).toContain(payload);
    });
});

/**
 * The overview renders into elements that only exist once it is mounted. Live
 * updates keep arriving while another view is open, so every painter has to be
 * a no-op rather than throw when its target is not in the DOM.
 */
describe("OverviewView before it is mounted", () => {
    it("renderStats does nothing without the stats grid", () => {
        const host = makeHost();
        const view = new OverviewView(host); // built, never mounted

        expect(() => view.renderStats()).not.toThrow();
        expect(host.root.querySelector("#af-stats-grid")).toBeNull();
    });

    it("renderNodes does nothing without a list or a container", () => {
        const view = new OverviewView(makeHost());

        expect(() => view.renderNodes()).not.toThrow();
    });
});

describe("OverviewView trends", () => {
    beforeEach(() => {
        document.body.innerHTML = "";
    });

    it("draws each card's trend on build and repaints it when asked", () => {
        const host = makeHost([agent("worker")]);
        let rate = [{ t: 0, v: 1 }];
        host.agentTrend = name => (name === "worker" ? rate : undefined);
        mount(host);
        const value = (): string | null | undefined =>
            host.root.querySelector('[data-id="worker"] .af-card-trend-value')?.textContent;
        expect(value()).toBe("1.0/min");

        rate = [{ t: 0, v: 5 }];
        new OverviewView(host).paintTrends();
        expect(value()).toBe("5.0/min");
    });

    it("opens an agent's history from its card's History button", () => {
        const host = makeHost([agent("worker")]);
        mount(host);
        host.root.querySelector<HTMLButtonElement>('[data-id="worker"] .af-history-btn')!.click();
        expect(host.onOpenTrend).toHaveBeenCalledWith("agents", "worker");
    });

    it("draws each remote node as a card with its manifest and trend, and opens its history", () => {
        const host = makeHost([agent("worker")]);
        host.remoteNodes.set("rpi", {
            agents: ["flic"],
            lastSeen: Date.now(),
            readings: { cpu_pct: 7 },
            manifest: { arch: "aarch64" },
        });
        host.nodeTrend = name => (name === "rpi" ? { cpu: [{ t: 0, v: 7 }], free: [] } : undefined);
        mount(host);

        const card = host.root.querySelector<HTMLElement>('.af-node-card[data-node="rpi"]')!;
        expect(card.querySelector(".af-node-machine")?.textContent).toBe("aarch64");
        expect(card.querySelector(".af-node-readings")?.textContent).toBe("CPU 7%");
        expect(card.querySelectorAll(".af-node-trend").length).toBe(2);

        byRole(card, "button", "History of rpi").click();
        expect(host.onOpenTrend).toHaveBeenCalledWith("nodes", "rpi");
    });

    it("hands a press on an offline node's Remove button to the host", () => {
        const host = makeHost();
        (host.remoteNodes as Map<string, RemoteNode>).set("attic", { agents: ["cam"], lastSeen: 0 });
        mount(host);

        const remove = byRole(host.root, "button", "Remove node attic");
        remove.click();
        expect(host.onRemoveNode).toHaveBeenCalledWith("attic", remove);
    });
});

describe("a card's state for its dot", () => {
    beforeEach(() => {
        document.body.innerHTML = "";
    });

    it("is set when the card is drawn and kept current when it is patched", () => {
        // The dot's freshness reads it: a stopped agent is expected to be quiet.
        const host = makeHost([agent("worker")]);
        const view = mount(host);
        const card = (): HTMLElement => host.root.querySelector<HTMLElement>('[data-id="worker"]')!;
        expect(card().dataset["state"]).toBe("running");

        view.patchCard(agent("worker", { state: "stopped" }));

        expect(card().dataset["state"]).toBe("stopped");
    });
});

describe("OverviewView left-out packages", () => {
    beforeEach(() => localStorage.clear());

    it("adds the notice to a mounted overview when the server says, once", () => {
        const host = makeHost();
        const view = new OverviewView(host);
        host.root.append(view.build());
        localStorage.setItem(BLOCKED_PACKAGES_KEY, "acme");

        view.renderBlockedNotice();
        view.renderBlockedNotice();

        expect(host.root.querySelectorAll("[role=status]")).toHaveLength(1);
    });

    it("builds the notice with the overview once the name is known", () => {
        localStorage.setItem(BLOCKED_PACKAGES_KEY, "acme");

        expect(new OverviewView(makeHost()).build().textContent).toContain("acme");
    });

    it("does nothing with no overview mounted or nothing to say", () => {
        const host = makeHost();
        const view = new OverviewView(host);
        view.renderBlockedNotice();
        host.root.append(view.build());
        view.renderBlockedNotice();

        expect(host.root.querySelector("[role=status]")).toBeNull();
    });
});
