/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * The versions of a generated agent's program, as `/api/code-versions` and
 * `/api/actors/<id>/code-versions` give them (`wactorz/core/code_versions.py`).
 */

/** Where a version came from: a spawn, a repair on main, or a repair on the agent's node. */
export type CodeSource = "spawn" | "repair" | "node_repair";

/** How a version went: in place with nothing heard yet, ran cleanly, failed again, or replaced. */
export type CodeOutcome = "running" | "ran_cleanly" | "failed" | "replaced";

/** One version, without its program. */
export interface CodeVersionSummary {
    version: number;
    sha256: string;
    source: CodeSource;
    /** When it was kept, in seconds since the epoch. */
    at: number;
    /** The error that led to it, redacted; null for a spawn. */
    error: string | null;
    outcome: CodeOutcome;
    /** Whether its spawn vouched for it, as a catalogue agent's does. */
    trusted: boolean;
    lines: number;
}

/** One version with its program. */
export interface CodeVersion extends CodeVersionSummary {
    code: string;
}

/** Which version is deployed, and the move that put it there: a stored model's pointer. */
export interface CodePointer {
    name: string;
    pointer: string;
    version: number;
    sha256: string;
    /** The version it named before, or null. */
    previous: number | null;
    moved_at: number;
    /** Who moved it: "repair", "node_repair", "spawn", "chat", "dashboard". */
    by: string;
    reason: string | null;
}

/** An agent main keeps a program for. */
export interface CodeAgent {
    actorId: string;
    name: string;
    /** The node it runs on, "" for main. */
    node: string;
    stopped: boolean;
    description: string;
}

/** An agent in the list, with the version it runs. */
export interface CodeAgentRow extends CodeAgent {
    active: CodeVersionSummary | null;
    /** How many versions are kept. */
    versions: number;
}

/** One agent's history: every kept version, oldest first, and the pointer. */
export interface CodeHistory {
    agent: CodeAgent;
    versions: CodeVersion[];
    active: CodePointer | null;
}

/** What a deploy or a rollback answers: whether it reached the agent, and the history after it. */
export interface CodeDeployAnswer extends CodeHistory {
    deployed: boolean;
    message: string;
}
