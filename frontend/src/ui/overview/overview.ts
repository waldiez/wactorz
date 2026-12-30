/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Overview view of the dashboard: the host-resource bar, summary stat cards,
 * the per-agent "wactor" card grid and the nodes panel. Reads shared state
 * through the host and routes card interactions back via `onChat` / `onCommand`.
 */
import type { AgentInfo, RemoteNode } from "../../types/agent";
import { STALE_MS } from "../../agents/liveness";
import { stateLabel, sortAgents } from "./agentState";
import {
    buildHostBar,
    buildStatCards,
    buildWactorCard,
    appendActionBtns,
    paintCardTrend,
    paintCard,
    type StatCardData,
    type AgentAction,
} from "./cards";
import { el, list, listItem, testId } from "../dom";
import { buildBlockedNotice, BLOCKED_NOTICE_ID } from "./blockedNotice";
import { buildNodeCard, type NodeTrend } from "./nodeCard";
import type { Point } from "../charts";
import type { TrendKind } from "./trendPanel";

export interface OverviewHost {
    readonly root: HTMLElement;
    readonly agents: ReadonlyMap<string, AgentInfo>;
    readonly lastHb: Map<string, number>;
    readonly remoteNodes: ReadonlyMap<string, RemoteNode>;
    readonly removingIds: Set<string>;
    /** What to call an agent on its card: its name, or `name@node` where the name is shared. */
    label(agent: AgentInfo): string;
    /** [cpu, memUsedMb, memTotalMb] for the host bar. */
    hostStats(): [number | null, number | null, number | null];
    /** Inputs for the summary stat cards. */
    statData(): StatCardData;
    /** Open chat with the agent `id`. */
    onChat(id: string): void;
    /** Run a control command (start/stop/delete) on an agent. */
    onCommand(id: string, action: AgentAction, btn: HTMLButtonElement): void;
    /** An agent's messages per minute over the last hour, once fetched. */
    agentTrend(name: string): Point[] | undefined;
    /** A node's trend over the last hour, once fetched. */
    nodeTrend(name: string): NodeTrend | undefined;
    /** Open the history of an agent or a node. */
    onOpenTrend(kind: TrendKind, name: string): void;
    /** Remove an offline node, and its agents with it. */
    onRemoveNode(name: string, btn: HTMLButtonElement): void;
}

/** A panel's heading and the line beside it that says where its data comes from. */
function panelHead(title: string, source: string): HTMLElement {
    const head = el("div", "af-panel-head");
    head.append(el("h3", "", title), el("span", "", source));
    return head;
}

export class OverviewView {
    constructor(private host: OverviewHost) {}

    /** Build the full overview element: host bar, stat cards, wactor grid and nodes panel. */
    build(): HTMLElement {
        const root = el("div", "af-overview");
        const blocked = buildBlockedNotice();
        if (blocked) {
            root.appendChild(blocked);
        }

        const [cpu, memUsed, memTotal] = this.host.hostStats();
        root.appendChild(buildHostBar(cpu, memUsed, memTotal));

        const statsGrid = el("div", "af-stats-grid");
        statsGrid.id = "af-stats-grid";
        buildStatCards(statsGrid, this.host.statData());
        root.appendChild(statsGrid);

        const panels = el("div", "af-overview-panels");
        panels.append(this._buildWactorPanel(), this._buildNodesPanel());
        root.appendChild(panels);
        return root;
    }

    /** Show the notice of left-out packages once the server has said (no-op if not mounted). */
    renderBlockedNotice(): void {
        const overview = this.host.root.querySelector<HTMLElement>(".af-overview");
        if (!overview || overview.querySelector(`#${BLOCKED_NOTICE_ID}`)) {
            return;
        }
        const blocked = buildBlockedNotice();
        if (blocked) {
            overview.prepend(blocked);
        }
    }

    /** Re-render the summary stat cards in place (no-op if not mounted). */
    renderStats(): void {
        const grid = this.host.root.querySelector<HTMLElement>("#af-stats-grid");
        if (grid) {
            buildStatCards(grid, this.host.statData());
        }
    }

    /** Reconcile the wactor card grid: remove dead cards and add new ones (sorted). */
    renderCards(): void {
        const grid = this.host.root.querySelector<HTMLElement>("#af-wactor-cards");
        if (!grid) {
            return;
        }
        const sorted = sortAgents(this.host.agents.values());
        const live = new Set(sorted.map(a => a.id));
        grid.querySelectorAll<HTMLElement>("[data-id]").forEach(el => {
            if (!live.has(el.dataset["id"]!)) {
                this.host.removingIds.delete(el.dataset["id"]!);
                el.remove();
            }
        });
        sorted.forEach(agent => {
            if (!grid.querySelector(`[data-id="${CSS.escape(agent.id)}"]`)) {
                grid.appendChild(this._buildCard(agent));
            }
        });
    }

    /** Paint every mounted card's activity trend from what has been fetched. */
    paintTrends(): void {
        this.host.root.querySelectorAll<HTMLElement>("#af-wactor-cards [data-id]").forEach(card => {
            const name = card.dataset["name"];
            if (name !== undefined) {
                paintCardTrend(card, this.host.agentTrend(name));
            }
        });
    }

    /** Update one card's state, name, node and controls in place, rebuilding the grid if it's missing. */
    patchCard(agent: AgentInfo): void {
        if (this.host.removingIds.has(agent.id)) {
            return;
        }
        const card = this.host.root.querySelector<HTMLElement>(`[data-id="${CSS.escape(agent.id)}"]`);
        if (!card) {
            this.renderCards();
            return;
        }
        const label = this.host.label(agent);
        paintCard(card, agent, label);
        this._rebuildControls(card, agent, label);
    }

    /** Render the nodes panel (local + remote nodes with online/offline pills) into `container` or the mounted list. */
    renderNodes(container?: HTMLElement): void {
        const list = container ?? this.host.root.querySelector<HTMLElement>("#af-node-list");
        if (!list) {
            return;
        }
        // Remote-runner agents carry a `node` and belong to that remote node's list;
        // the local node lists only agents running here (no `node`).
        const agentNames = [...this.host.agents.values()].filter(a => !a.node).map(a => a.name);
        const items: HTMLElement[] = [
            this._buildNodeItem("local", agentNames.length > 0 ? agentNames.join(", ") : "no agents", true),
        ];
        const now = Date.now();
        for (const [name, info] of this.host.remoteNodes) {
            const trend = this.host.nodeTrend(name);
            items.push(
                buildNodeCard(
                    {
                        ...info,
                        name,
                        online: now - info.lastSeen < STALE_MS,
                        ...(trend !== undefined && { trend }),
                    },
                    node => this.host.onOpenTrend("nodes", node),
                    (node, btn) => this.host.onRemoveNode(node, btn),
                ),
            );
        }
        list.replaceChildren(...items);
    }

    /**
     * Build one node row. Node/agent names arrive from untrusted MQTT topics, so
     * all dynamic text is set via `textContent` — never interpolated into HTML.
     */
    private _buildNodeItem(name: string, meta: string, online: boolean): HTMLElement {
        const item = listItem(testId(el("div", "af-node-item"), "node"), name);
        item.dataset["node"] = name;

        const info = el("div");
        info.append(el("div", "af-node-name", name), testId(el("div", "af-node-meta", meta), "node-agents"));

        const pill = el(
            "span",
            `af-node-pill ${online ? "online" : "offline"}`,
            online ? "online" : "offline",
        );

        item.append(info, pill);
        return item;
    }

    private _buildWactorPanel(): HTMLElement {
        const wp = el("section", "af-panel");
        wp.appendChild(panelHead("Wactorz", "actor model · MQTT pub-sub"));
        const grid = list(el("div", "af-cards-grid"), "Agents");
        grid.id = "af-wactor-cards";
        sortAgents(this.host.agents.values()).forEach(agent => grid.appendChild(this._buildCard(agent)));
        wp.appendChild(grid);
        return wp;
    }

    private _buildNodesPanel(): HTMLElement {
        const np = el("section", "af-panel");
        np.appendChild(panelHead("Nodes", "from heartbeat telemetry"));
        const nodeList = list(el("div", "af-node-list"), "Nodes");
        nodeList.id = "af-node-list";
        np.appendChild(nodeList);
        this.renderNodes(nodeList);
        return np;
    }

    private _buildCard(agent: AgentInfo): HTMLElement {
        const card = buildWactorCard(
            agent,
            this.host.lastHb.get(agent.id) ?? 0,
            {
                onChat: a => this.host.onChat(a.id),
                onCommand: (id, action, btn) => this.host.onCommand(id, action, btn),
                onHistory: a => this.host.onOpenTrend("agents", a.name),
            },
            this.host.label(agent),
        );
        paintCardTrend(card, this.host.agentTrend(agent.name));
        return card;
    }

    private _rebuildControls(card: HTMLElement, agent: AgentInfo, label: string): void {
        const controls = card.querySelector<HTMLElement>(".af-card-controls");
        if (!controls) {
            return;
        }
        const chatBtn = controls.querySelector<HTMLButtonElement>(".af-chat-btn");
        if (chatBtn) {
            chatBtn.hidden = stateLabel(agent.state) === "stopped";
        }
        // Only replace the action buttons — the delegated click listener stays.
        controls.querySelectorAll("[data-action]").forEach(b => b.remove());
        appendActionBtns(controls, agent, label);
    }
}
