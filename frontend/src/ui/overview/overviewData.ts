/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * What the overview fetches on a timer rather than hears live: each agent's
 * activity over the last hour for its card, and for each node its manifest and
 * its last hour of CPU and free memory.
 *
 * One request covers every agent's card. Nodes are few, so each has its own.
 * Nothing is fetched while the page is hidden. While another view is showing,
 * only the list of nodes is: by it the page decides which nodes and agents are
 * gone, and every view names agents.
 */
import type { NodeListing } from "../../types/agent";
import { fetchAgentsField, fetchHistory, fetchNodes } from "../../io/historyApi";
import type { NodeTrend } from "./nodeCard";
import type { Point } from "../charts";
import { levels, perMinute, samplesOf } from "./trend";

/** How often the overview's trends are refreshed: about as often as the history is sampled. */
export const REFRESH_MS = 60_000;

/** The span of a card's trend, in hours. */
export const CARD_HOURS = 1;

/** What the poller asks of the dashboard. */
export interface OverviewDataHost {
    /** Whether the overview is the view showing. */
    isOverview(): boolean;
    /** The names of the remote nodes the dashboard has heard from. */
    nodeNames(): string[];
    /** Something was fetched; repaint what draws from it. */
    onUpdate(): void;
}

/** The readers the poller uses; replaced in tests. */
export interface OverviewReaders {
    agentsField: typeof fetchAgentsField;
    nodes: typeof fetchNodes;
    history: typeof fetchHistory;
}

const READERS: OverviewReaders = { agentsField: fetchAgentsField, nodes: fetchNodes, history: fetchHistory };

/** The overview's fetched data, and the timer that keeps it fresh. */
export class OverviewData {
    /** Each agent's messages per minute over the last hour, by name. */
    readonly agentRates = new Map<string, Point[]>();
    /** Each node's trend over the last hour, by name. */
    readonly nodeTrends = new Map<string, NodeTrend>();
    /** Each node as the server lists it, manifest included, by name. */
    readonly listings = new Map<string, NodeListing>();
    /** When the server was asked for `listings` (ms), or null while it has not answered. */
    listedAt: number | null = null;
    /** How many times the server was asked for `listings`: each request's number, in the order they were made. */
    private _asked = 0;
    /** The last request whose answer is settled. One to it or to any before it is out of date, and dropped. */
    private _settled = 0;
    private _timer: ReturnType<typeof setInterval> | null = null;

    constructor(
        private readonly _host: OverviewDataHost,
        private readonly _read: OverviewReaders = READERS,
    ) {}

    /** Fetch now, then every `REFRESH_MS` while the page is visible: everything on the overview, else the nodes. */
    start(): void {
        this.stop();
        void this.refresh();
        this._timer = setInterval(() => {
            if (!document.hidden) {
                void (this._host.isOverview() ? this.refresh() : this.refreshListings());
            }
        }, REFRESH_MS);
    }

    /** Stop refreshing. */
    stop(): void {
        if (this._timer) {
            clearInterval(this._timer);
            this._timer = null;
        }
    }

    /** Fetch the list of nodes once, keeping the last one when that fails. */
    async refreshListings(): Promise<void> {
        await this._readListings();
        this._host.onUpdate();
    }

    /** Take a node the server has removed off the list, whatever an answer already on its way says. */
    forget(name: string): void {
        this.listings.delete(name);
        this._settled = this._asked;
    }

    private async _readListings(): Promise<void> {
        const askedAt = Date.now();
        const request = ++this._asked;
        const listings = await this._read.nodes();
        if (!listings || request <= this._settled) {
            return;
        }
        this._settled = request;
        this.listedAt = askedAt;
        this.listings.clear();
        for (const listing of listings) {
            this.listings.set(listing.node, listing);
        }
    }

    /** Fetch everything once, keeping what a failed request would have replaced. */
    async refresh(): Promise<void> {
        const [rates] = await Promise.all([
            this._read.agentsField("messages_processed", CARD_HOURS),
            this._readListings(),
        ]);
        if (rates) {
            this.agentRates.clear();
            for (const [name, samples] of rates) {
                this.agentRates.set(name, perMinute(samples));
            }
        }
        const names = new Set([...this.listings.keys(), ...this._host.nodeNames()]);
        await Promise.all(
            [...names].map(async name => {
                const rows = await this._read.history("nodes", name, CARD_HOURS);
                if (rows) {
                    this.nodeTrends.set(name, {
                        cpu: levels(samplesOf(rows, "cpu_pct")),
                        free: levels(samplesOf(rows, "mem_free_mb")),
                    });
                }
            }),
        );
        this._host.onUpdate();
    }
}
