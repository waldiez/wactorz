/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * The programs generated agents have run, from the server (`/api/code-versions`),
 * and the deploy of one. A refusal says why: a version that is not kept, or one
 * already running.
 */
import type { CodeAgentRow, CodeDeployAnswer, CodeHistory } from "../types/codeVersions";
import { posting, requestJson, type Answer } from "./api";

/** `{ reason }` when there is one, and `keep_state: false` when the agent is to start afresh. */
function body(reason: string, keepState: boolean): object {
    return { ...(reason ? { reason } : {}), ...(keepState ? {} : { keep_state: false }) };
}

/** Reads agents' program versions and deploys one, against the server at `apiBase`. */
export class CodeVersionsApi {
    constructor(private readonly apiBase: string) {}

    /** Every agent main keeps a program for, with the version it runs. */
    async list(): Promise<Answer<CodeAgentRow[]>> {
        const got = await requestJson<{ agents?: CodeAgentRow[] }>(`${this.apiBase}/api/code-versions`);
        return got.ok ? { ok: true, value: got.value.agents ?? [] } : got;
    }

    /** One agent's kept versions, with their programs. `agent` is its id, name or `name@node`. */
    history(agent: string): Promise<Answer<CodeHistory>> {
        return requestJson<CodeHistory>(this._url(agent));
    }

    /**
     * Put `agent` on `version`, saying `reason` when there is one. With `keepState` (the
     * default) the agent goes on with what it holds; without, it starts again on the version.
     */
    deploy(agent: string, version: number, reason = "", keepState = true): Promise<Answer<CodeDeployAnswer>> {
        return requestJson<CodeDeployAnswer>(
            `${this._url(agent)}/${version}/deploy`,
            posting(body(reason, keepState)),
        );
    }

    /** Put `agent` back on the version it last left; `keepState` as for `deploy`. */
    rollback(agent: string, reason = "", keepState = true): Promise<Answer<CodeDeployAnswer>> {
        return requestJson<CodeDeployAnswer>(
            `${this._url(agent)}/rollback`,
            posting(body(reason, keepState)),
        );
    }

    private _url(agent: string): string {
        return `${this.apiBase}/api/actors/${encodeURIComponent(agent)}/code-versions`;
    }
}
