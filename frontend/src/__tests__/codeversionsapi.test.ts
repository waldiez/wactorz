/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * The reader of `/api/code-versions`: what it asks, under which address, and
 * what a refusal says.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { CodeVersionsApi } from "../io/codeVersionsApi";

function answering(status: number, body: unknown) {
    return vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(body), { status }));
}

afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

describe("CodeVersionsApi", () => {
    it("lists the agents, under the ingress path", async () => {
        const fetched = answering(200, { agents: [{ name: "collector" }] });
        vi.stubGlobal("fetch", fetched);

        const got = await new CodeVersionsApi("/ingress").list();

        expect(got).toEqual({ ok: true, value: [{ name: "collector" }] });
        expect(fetched.mock.calls[0]?.[0]).toBe("/ingress/api/code-versions");
    });

    it("reads one agent's history by its address, escaped", async () => {
        const fetched = answering(200, { versions: [] });
        vi.stubGlobal("fetch", fetched);

        await new CodeVersionsApi("").history("collector@rpi kitchen");

        expect(fetched.mock.calls[0]?.[0]).toBe("/api/actors/collector%40rpi%20kitchen/code-versions");
    });

    it("deploys a version and rolls back, with the reason when there is one", async () => {
        const fetched = answering(200, { deployed: true, message: "ok", versions: [] });
        vi.stubGlobal("fetch", fetched);
        const api = new CodeVersionsApi("");

        await api.deploy("collector", 3, "the repair is worse");
        await api.rollback("collector");

        const calls = fetched.mock.calls as [string, RequestInit][];
        const [deployUrl, deployInit] = calls[0]!;
        const [backUrl, backInit] = calls[1]!;
        expect(deployUrl).toBe("/api/actors/collector/code-versions/3/deploy");
        expect(deployInit.method).toBe("POST");
        expect(deployInit.body).toBe(JSON.stringify({ reason: "the repair is worse" }));
        expect(backUrl).toBe("/api/actors/collector/code-versions/rollback");
        expect(backInit.body).toBe(JSON.stringify({}));
    });

    it("asks for a fresh start only when the agent is not to keep what it holds", async () => {
        const fetched = answering(200, { deployed: true, message: "ok", versions: [] });
        vi.stubGlobal("fetch", fetched);
        const api = new CodeVersionsApi("");

        await api.deploy("collector", 2, "", false);
        await api.rollback("collector", "worse", false);

        const calls = fetched.mock.calls as [string, RequestInit][];
        expect(calls[0]![1].body).toBe(JSON.stringify({ keep_state: false }));
        expect(calls[1]![1].body).toBe(JSON.stringify({ reason: "worse", keep_state: false }));
    });

    it("says the server's words for a refusal", async () => {
        vi.stubGlobal("fetch", answering(409, { error: "collector already runs version 1" }));

        const got = await new CodeVersionsApi("").deploy("collector", 1);

        expect(got.ok).toBe(false);
        expect(!got.ok && got.error).toContain("already runs version 1");
    });
});
