/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * The Code view: every generated agent main keeps a program for, and the one the
 * address names (`#/code/<agent>`) beside it, or on a phone in its place.
 *
 * For that agent it shows the program it runs, every version a spawn or a repair
 * left, newest first, with where each came from, the error that led to it and
 * how it went, and what a version changes: against the one running, or, for the
 * one running, against the version it replaced. Any other version can be
 * deployed, and the one before rolled back to, through a confirm dialog that
 * takes an optional reason; the server's refusal, if it refuses, is said in a
 * notice. A program is shown as text, line by line, and never as markup: it is
 * whatever the model wrote.
 *
 * Reads overlap -- a deploy, a refresh, a click on another agent -- so each is
 * numbered and only the answer to the newest is drawn.
 */
import type { CodeVersionsApi } from "../../io/codeVersionsApi";
import { formatRoute } from "../../router";
import { timeLabel, toMs } from "../../time";
import type {
    CodeAgent,
    CodeAgentRow,
    CodeDeployAnswer,
    CodeHistory,
    CodeOutcome,
    CodeSource,
    CodeVersion,
} from "../../types/codeVersions";
import { toast } from "../ToastManager";
import { confirmWithReason } from "../shell/confirmDialog";
import { sayRefusal } from "../shell/mutate";
import { button, el, labelled, list, listItem, named, pressed } from "../dom";
import { lineDiff } from "./lineDiff";

/** What the view reads from the server: the calls of `CodeVersionsApi` it makes. */
export type CodeReader = Pick<CodeVersionsApi, "list" | "history" | "deploy" | "rollback">;

/** How each source of a version is said. */
const SOURCE_LABEL: Record<CodeSource, string> = {
    spawn: "Spawned",
    repair: "Repaired on main",
    node_repair: "Repaired on its node",
};

/** How each outcome is said. */
const OUTCOME_LABEL: Record<CodeOutcome, string> = {
    running: "running",
    ran_cleanly: "ran cleanly",
    failed: "failed again",
    replaced: "replaced",
};

/** The address that names `agent`: its name, or `name@node` for one on a node. */
export function agentKey(agent: Pick<CodeAgent, "name" | "node">): string {
    return agent.node ? `${agent.name}@${agent.node}` : agent.name;
}

/** The address of `agent`'s page; the list's, for "". */
export function codeHref(agent: string): string {
    return formatRoute({ view: "code", path: agent ? [agent] : [] });
}

/** A one-line summary of where a version came from and when. */
export function versionLine(version: Pick<CodeVersion, "source" | "at" | "lines">): string {
    const lines = `${version.lines} ${version.lines === 1 ? "line" : "lines"}`;
    return `${SOURCE_LABEL[version.source] ?? version.source} · ${timeLabel(toMs(version.at))} · ${lines}`;
}

/** One agent in the list: a link to it, the version it runs, where it runs. */
function listRow(row: CodeAgentRow, open: string): HTMLElement {
    const key = agentKey(row);
    const link = el("a", `af-code-row${key === open ? " open" : ""}`);
    link.href = codeHref(key);
    if (key === open) {
        link.setAttribute("aria-current", "page");
    }
    const runs = row.active ? `v${row.active.version}` : "";
    const where = [row.node ? `on ${row.node}` : "on main", row.stopped ? "stopped" : ""].filter(Boolean);
    link.append(
        el("span", "af-code-row-name", row.name),
        el("span", "af-code-row-version", runs),
        el(
            "span",
            "af-code-row-line",
            `${where.join(", ")} · ${row.versions} ${row.versions === 1 ? "version" : "versions"}`,
        ),
    );
    const item = el("li");
    item.appendChild(link);
    return item;
}

/** A program, line by line, as text. */
function programBlock(code: string, label: string): HTMLElement {
    // A region a keyboard can reach: it scrolls, and a long program is read by scrolling it.
    const pre = labelled(el("pre", "af-code-program"), label);
    pre.setAttribute("role", "region");
    pre.appendChild(el("code", "", code));
    pre.tabIndex = 0;
    return pre;
}

/** What `after` changes in `before`, each line marked + or - as well as coloured. */
function diffBlock(before: string, after: string, label: string): HTMLElement {
    const lines = lineDiff(before, after);
    if (lines === null) {
        return el("p", "af-code-note", "These two versions are too long to compare here.");
    }
    if (lines.every(line => line.kind === "same")) {
        return el("p", "af-code-note", "The two programs are the same.");
    }
    const pre = labelled(el("pre", "af-code-diff"), label);
    pre.setAttribute("role", "region");
    pre.tabIndex = 0;
    const mark = { same: "  ", added: "+ ", removed: "- " } as const;
    for (const line of lines) {
        pre.appendChild(el("span", `af-code-diff-line ${line.kind}`, `${mark[line.kind]}${line.text}\n`));
    }
    return pre;
}

/** What a person said when asked to deploy: why, and whether the agent keeps what it holds. */
interface DeployAnswer {
    reason: string;
    keepState: boolean;
}

/** What deploying `version` does to `agent`, said before it is done. */
function deployMessage(agent: CodeAgent, version: number): string {
    const name = agent.node ? `${agent.name} on ${agent.node}` : agent.name;
    if (agent.stopped) {
        return `${name} is stopped. Version ${version} of its program is saved and runs when it is started.`;
    }
    if (agent.node) {
        return (
            `${name} is started again on version ${version} by its node. It keeps what it saved ` +
            "with agent.persist; what it holds only in memory starts empty."
        );
    }
    return `${name} runs version ${version} of its program from here on.`;
}

/** The id of the words under the keep box, which describe it without being its name. */
const KEEP_HINT_ID = "af-code-keep-hint";

/** The choice to keep what an agent on main holds: ticked, as after a repair. */
function keepStateBox(): { field: HTMLElement; box: HTMLInputElement } {
    const field = el("div", "af-code-keep");
    const choice = el("label", "af-code-keep-choice");
    const box = el("input");
    box.type = "checkbox";
    box.checked = true;
    box.setAttribute("aria-describedby", KEEP_HINT_ID);
    choice.append(box, el("span", "", "Keep what it holds now"));
    const hint = el(
        "p",
        "af-code-keep-hint",
        "Its memory, module values and saved keys go on. Untick to start it afresh, keeping only what it saved with agent.persist.",
    );
    hint.id = KEEP_HINT_ID;
    field.append(choice, hint);
    return { field, box };
}

/** Ask before `version` of `agent`'s program is put in place; null for no. */
async function askToDeploy(
    agent: CodeAgent,
    version: number,
    rollback: boolean,
): Promise<DeployAnswer | null> {
    // Only an agent running on main can go on with what it holds: a node starts it again.
    const choice = agent.node || agent.stopped ? null : keepStateBox();
    const reason = await confirmWithReason({
        title: rollback ? `Roll back to version ${version}?` : `Deploy version ${version}?`,
        message: deployMessage(agent, version),
        confirmLabel: rollback ? "Roll back" : "Deploy",
        ...(choice ? { extra: choice.field } : {}),
    });
    return reason === null ? null : { reason, keepState: choice?.box.checked ?? true };
}

export class CodeView {
    private readonly _root = el("div", "af-code");
    private readonly _filter = named(el("input", "af-code-filter"), "filter", "Filter agents");
    private readonly _list = list(el("ul", "af-code-list"), "Agents with a program");
    private readonly _pane = labelled(el("section", "af-code-pane"), "Program");
    private readonly _count = el("span", "af-code-count");
    private _agents: CodeAgentRow[] | null = null;
    private _listError = "";
    private _open = "";
    private _history: CodeHistory | null = null;
    private _historyError = "";
    /** The version whose changes are shown, or null for none. */
    private _selected: number | null = null;
    /** Whether a deploy asked for here is on its way. */
    private _busy = false;
    /** The number of the newest read of the open agent; an older answer is dropped. */
    private _reads = 0;

    constructor(private readonly api: CodeReader) {
        this._filter.type = "search";
        this._filter.placeholder = "Filter by name";
        this._filter.addEventListener("input", () => this._drawList());
        const heading = el("header", "af-code-heading");
        heading.append(
            el("h1", "af-code-page-title", "Code"),
            el(
                "p",
                "af-code-lead",
                "The program each generated agent runs, every version a spawn or a repair left, and the one to go back to.",
            ),
        );
        const title = el("div", "af-code-side-head");
        title.append(el("h2", "af-code-title", "Agents"), this._count);
        const side = el("aside", "af-code-side");
        side.append(title, this._filter, this._list);
        const columns = el("div", "af-code-columns");
        columns.append(side, this._pane);
        this._root.append(heading, columns);
    }

    /** The agent open, for the address: "" for the list alone. */
    get open(): string {
        return this._open;
    }

    /** Open `agent` (its name, or `name@node`; "" for none), as the address asks. */
    show(agent: string): void {
        if (agent === this._open) {
            return;
        }
        this._open = agent;
        this._history = null;
        this._historyError = "";
        this._selected = null;
        this._draw();
        void this._readHistory();
    }

    /** The view's element, read afresh from the server. Built once and kept, so the
     *  filter keeps what was typed in it across redraws of the dashboard. */
    build(): HTMLElement {
        this._draw();
        void this.refresh();
        return this._root;
    }

    /** Read the list and the open agent again. */
    async refresh(): Promise<void> {
        await Promise.all([this._readList(), this._readHistory()]);
    }

    private async _readList(): Promise<void> {
        const got = await this.api.list();
        if (got.ok) {
            this._agents = got.value;
            this._listError = "";
        } else {
            this._listError = got.error;
        }
        this._drawList();
    }

    private async _readHistory(): Promise<void> {
        const agent = this._open;
        const read = ++this._reads;
        if (!agent) {
            this._drawPane();
            return;
        }
        const got = await this.api.history(agent);
        if (read !== this._reads || agent !== this._open) {
            return;
        }
        if (got.ok) {
            this._history = got.value;
            this._historyError = "";
        } else {
            this._history = null;
            this._historyError = got.error;
        }
        this._drawPane();
    }

    private _draw(): void {
        this._root.classList.toggle("has-open", Boolean(this._open));
        this._drawList();
        this._drawPane();
    }

    private _drawList(): void {
        this._list.replaceChildren();
        const agents = this._agents;
        this._count.textContent = agents
            ? `${agents.length} ${agents.length === 1 ? "agent" : "agents"}`
            : "";
        if (this._listError) {
            this._list.appendChild(el("li", "af-code-note", `Could not read the agents: ${this._listError}`));
            return;
        }
        if (agents === null) {
            this._list.appendChild(el("li", "af-code-note", "Reading…"));
            return;
        }
        if (agents.length === 0) {
            this._list.appendChild(el("li", "af-code-note", "No generated agent is running a program."));
            return;
        }
        const wanted = this._filter.value.trim().toLowerCase();
        const shown = agents.filter(row => !wanted || agentKey(row).toLowerCase().includes(wanted));
        if (shown.length === 0) {
            this._list.appendChild(el("li", "af-code-note", "No agent matches."));
        }
        for (const row of shown) {
            this._list.appendChild(listRow(row, this._open));
        }
    }

    private _drawPane(): void {
        this._pane.replaceChildren();
        const notice = this._paneNotice();
        if (notice) {
            this._pane.append(...notice);
            return;
        }
        const history = this._history!;
        const running = history.versions.find(v => v.version === history.active?.version) ?? null;
        this._pane.append(this._summaryCard(history, running));
        if (running) {
            const card = el("section", "af-code-card");
            card.append(
                el("h3", "af-code-card-title", `Running program · version ${running.version}`),
                programBlock(running.code, `Version ${running.version} of ${history.agent.name}'s program`),
            );
            this._pane.appendChild(card);
        }
        const changes = this._changesCard(history, running);
        if (changes) {
            this._pane.appendChild(changes);
        }
        this._pane.appendChild(this._versionsCard(history, running));
    }

    /** What the pane says in place of a history: nothing open, a refusal, or a read under way. */
    private _paneNotice(): HTMLElement[] | null {
        if (!this._open) {
            return [el("p", "af-code-note", "Choose an agent to see its program.")];
        }
        if (this._historyError) {
            const back = el("a", "af-code-back", "All agents");
            back.href = codeHref("");
            return [el("p", "af-code-note", `Could not read ${this._open}: ${this._historyError}`), back];
        }
        return this._history === null ? [el("p", "af-code-note", "Reading…")] : null;
    }

    private _summaryCard(history: CodeHistory, running: CodeVersion | null): HTMLElement {
        const { agent, active } = history;
        const card = el("section", "af-code-card");
        const back = el("a", "af-code-back", "All agents");
        back.href = codeHref("");
        card.append(back, el("h2", "af-code-agent", agent.name));
        const where = agent.node ? `Runs on node ${agent.node}` : "Runs on main";
        card.appendChild(el("p", "af-code-where", agent.stopped ? `${where}, stopped` : where));
        if (agent.description) {
            card.appendChild(el("p", "af-code-description", agent.description));
        }
        if (running && active) {
            const moved = `Version ${running.version} since ${timeLabel(toMs(active.moved_at))}, put there by ${active.by}`;
            card.appendChild(
                el("p", "af-code-pointer", active.reason ? `${moved}: ${active.reason}` : `${moved}.`),
            );
        }
        const previous = active?.previous ?? null;
        if (previous !== null && history.versions.some(v => v.version === previous)) {
            const back = button("af-code-rollback", `Roll back to version ${previous}`);
            back.disabled = this._busy;
            back.addEventListener("click", () => void this._deploy(history, previous, true));
            card.appendChild(back);
        }
        return card;
    }

    private _versionsCard(history: CodeHistory, running: CodeVersion | null): HTMLElement {
        const card = el("section", "af-code-card");
        card.appendChild(el("h3", "af-code-card-title", "Versions"));
        const items = list(el("ol", "af-code-versions"), `Versions of ${history.agent.name}'s program`);
        for (const version of [...history.versions].reverse()) {
            items.appendChild(this._versionItem(history, version, running));
        }
        card.appendChild(items);
        return card;
    }

    private _versionItem(
        history: CodeHistory,
        version: CodeVersion,
        running: CodeVersion | null,
    ): HTMLElement {
        const isRunning = version.version === running?.version;
        const item = listItem(
            el("li", `af-code-version${isRunning ? " running" : ""}`),
            isRunning ? `Version ${version.version}, running` : `Version ${version.version}`,
        );
        const head = el("div", "af-code-version-head");
        head.append(
            el("span", "af-code-version-number", `Version ${version.version}`),
            el(
                "span",
                `af-code-outcome ${version.outcome}`,
                OUTCOME_LABEL[version.outcome] ?? version.outcome,
            ),
        );
        item.append(head, el("p", "af-code-version-line", versionLine(version)));
        if (version.error) {
            item.appendChild(el("p", "af-code-version-error", `After: ${version.error}`));
        }
        const actions = el("div", "af-code-version-actions");
        const shown = this._selected === version.version;
        const compare = pressed(button("af-code-compare", "Show changes"), shown);
        compare.setAttribute("aria-label", `Show changes in version ${version.version}`);
        compare.addEventListener("click", () => {
            this._selected = shown ? null : version.version;
            this._drawPane();
        });
        actions.appendChild(compare);
        if (!isRunning) {
            const deploy = button("af-code-deploy", `Deploy version ${version.version}`);
            deploy.disabled = this._busy;
            deploy.addEventListener("click", () => void this._deploy(history, version.version, false));
            actions.appendChild(deploy);
        }
        item.appendChild(actions);
        return item;
    }

    /** What the version chosen changes: against the one running, or the running one against its predecessor. */
    private _changesCard(history: CodeHistory, running: CodeVersion | null): HTMLElement | null {
        const chosen = history.versions.find(v => v.version === this._selected);
        if (!chosen) {
            return null;
        }
        let before: CodeVersion | undefined;
        let title: string;
        if (running && chosen.version !== running.version) {
            before = running;
            title = `What deploying version ${chosen.version} changes in version ${running.version}`;
        } else {
            const index = history.versions.indexOf(chosen);
            before = index > 0 ? history.versions[index - 1] : undefined;
            title = before
                ? `What version ${chosen.version} changed in version ${before.version}`
                : `Version ${chosen.version} is the first kept`;
        }
        const card = el("section", "af-code-card");
        card.appendChild(el("h3", "af-code-card-title", title));
        card.appendChild(
            before ? diffBlock(before.code, chosen.code, title) : programBlock(chosen.code, title),
        );
        return card;
    }

    private async _deploy(history: CodeHistory, version: number, rollback: boolean): Promise<void> {
        if (this._busy) {
            return;
        }
        const agent = this._open;
        const asked = await askToDeploy(history.agent, version, rollback);
        if (asked === null || agent !== this._open) {
            return;
        }
        this._busy = true;
        this._drawPane();
        const { reason, keepState } = asked;
        const got = rollback
            ? await this.api.rollback(agent, reason, keepState)
            : await this.api.deploy(agent, version, reason, keepState);
        this._busy = false;
        if (!got.ok) {
            sayRefusal(
                got,
                `Couldn't deploy version ${version}`,
                `Unconfirmed: deploying version ${version}`,
            );
            this._drawPane();
            return;
        }
        this._deployed(agent, version, got.value);
        await this._readList();
    }

    /** A deploy the server took: draw the history it answered with, and say what came of it. */
    private _deployed(agent: string, version: number, answer: CodeDeployAnswer): void {
        this._reads++;
        if (agent === this._open) {
            this._history = answer;
            this._historyError = "";
            this._selected = null;
        }
        toast.show({
            type: answer.deployed ? "system" : "alert-warning",
            title: answer.deployed ? `Version ${version} deployed` : `Version ${version} saved`,
            message: answer.message,
        });
        this._drawPane();
    }
}
