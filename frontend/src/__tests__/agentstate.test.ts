/**
 * SPDX-License-Identifier: Apache-2.0
 */
import { describe, it, expect, vi, afterEach } from "vitest";
import {
    canDirectMessage,
    messageableNames,
    stateColor,
    stateLabel,
    sortAgents,
    relTime,
    MESSAGEABLE_PRIORITY,
} from "../ui/overview/agentState";
import type { AgentState } from "../types/agent";

describe("MESSAGEABLE_PRIORITY", () => {
    it("is the single pinned-order list shared by the picker and the sorter", () => {
        expect([...MESSAGEABLE_PRIORITY]).toEqual(["main", "home-assistant-agent", "catalog"]);
    });
});

describe("canDirectMessage", () => {
    it("always allows the pinned/system-chat agents even if protected", () => {
        expect(canDirectMessage({ name: "main", protected: true })).toBe(true);
        expect(canDirectMessage({ name: "catalog", protected: true })).toBe(true);
    });
    it("never allows the non-chat system agents", () => {
        expect(canDirectMessage({ name: "monitor-agent" })).toBe(false);
        expect(canDirectMessage({ name: "home-assistant-state-bridge" })).toBe(false);
    });
    it("never offers the chat transport, which reaches the agent list on every broker reconnect", () => {
        expect(canDirectMessage({ name: "io-gateway" })).toBe(false);
    });
    it("allows normal agents unless they are protected", () => {
        expect(canDirectMessage({ name: "worker" })).toBe(true);
        expect(canDirectMessage({ name: "worker", protected: true })).toBe(false);
    });
});

describe("messageableNames", () => {
    it("keeps only messageable agents and drops empty names", () => {
        expect(
            messageableNames([
                { name: "main", protected: true }, // pinned → kept
                { name: "monitor-agent" }, // system → dropped
                { name: "worker" }, // normal → kept
                { name: "locked", protected: true }, // protected → dropped
                { name: "" }, // empty → dropped
            ]),
        ).toEqual(["main", "worker"]);
    });

    it("calls each what the label says, so a shared name is offered as each address", () => {
        const agents = [{ name: "counter" }, { name: "counter", node: "pi" }];

        expect(messageableNames(agents, a => `${a.name}@${a.node ?? "main"}`)).toEqual([
            "counter@main",
            "counter@pi",
        ]);
    });
});

describe("stateColor / stateLabel", () => {
    it("treats an object state as failed (red)", () => {
        const failed = {} as unknown as AgentState;
        expect(stateColor(failed)).toBe("var(--af-danger)");
        expect(stateLabel(failed)).toBe("failed");
    });
    it("maps known string states to colours", () => {
        expect(stateColor("running" as AgentState)).toBe("var(--af-success)");
        expect(stateColor("initializing" as AgentState)).toBe("var(--af-info)");
        expect(stateColor("initializing" as AgentState)).toBe("var(--af-info)");
        expect(stateColor("stopped" as AgentState)).toBe("var(--af-neutral-solid)");
        expect(stateColor("???" as AgentState)).toBe("var(--af-success)"); // default
    });
    it("returns the state string as its own label", () => {
        expect(stateLabel("running" as AgentState)).toBe("running");
    });
});

describe("sortAgents", () => {
    it("pins main first, then sorts the rest alphabetically", () => {
        const out = sortAgents([{ name: "zeta" }, { name: "main" }, { name: "alpha" }]);
        expect(out.map(a => a.name)).toEqual(["main", "alpha", "zeta"]);
    });
});

describe("relTime", () => {
    afterEach(() => vi.useRealTimers());
    it("formats recent / seconds / minutes", () => {
        vi.useFakeTimers();
        vi.setSystemTime(100_000);
        expect(relTime(100_000)).toBe("now"); // 0s
        expect(relTime(100_000 - 12_000)).toBe("12s ago");
        expect(relTime(100_000 - 180_000)).toBe("3m ago");
        expect(relTime(100_000 - 7_200_000)).toBe("2h ago"); // ≥1h → hours
        expect(relTime(100_000 - 259_200_000)).toBe("3d ago"); // ≥24h → days
    });
});
