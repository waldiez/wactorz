/**
 * SPDX-License-Identifier: Apache-2.0
 */
import { describe, it, expect } from "vitest";
import {
    buildNameIndex,
    mapLogFeedItem,
    toAgentInfo,
    reconcileActorList,
    feedSeedItem,
    buildMetricsUpdate,
    heartbeatFeedItem,
    spawnTypeLabel,
    spawnFeedItem,
    alertKind,
    alertFeedItem,
    chatFeedItem,
    answerFeedItem,
    stoppedFeedItem,
    qaFlagFeedItem,
    logMessage,
    logFeedItem,
    completedFeedItem,
    nodeHeartbeatFeedItem,
    rawFeedItem,
} from "../agents/mapping";
import { resolveAgentName } from "../agents/naming";
import type { LogFeedItem, StatePatchAgent } from "../types/ws";
import type {
    HeartbeatPayload,
    SpawnPayload,
    AlertPayload,
    StatusPayload,
    LogPayload,
    NodeHeartbeatPayload,
    ChatMessage,
    MetricsPayload,
    AgentInfo,
    QaFlagPayload,
} from "../types/agent";
import { CLOSED_INDEX } from "../types/agent";

describe("toAgentInfo", () => {
    it("maps required fields with sensible defaults", () => {
        const out = toAgentInfo({ agent_id: "main-0001", name: "main" } as StatePatchAgent);
        expect(out).toMatchObject({
            id: "main-0001",
            name: resolveAgentName("main", "main-0001"),
            state: "running", // default when neither state nor status given
            protected: false,
        });
    });

    it("passes through known states and falls back to running for unknown", () => {
        expect(toAgentInfo({ agent_id: "a", state: "stopped" } as StatePatchAgent).state).toBe("stopped");
        expect(toAgentInfo({ agent_id: "a", state: "weird" } as StatePatchAgent).state).toBe("running");
    });

    it("reads the server's failed and idle", () => {
        expect(toAgentInfo({ agent_id: "a", state: "failed" } as StatePatchAgent).state).toEqual({
            failed: "",
        });
        expect(toAgentInfo({ agent_id: "a", state: "idle" } as StatePatchAgent).state).toBe("initializing");
    });

    it("reads an agent the server has not heard from as starting", () => {
        // A metric can open the server's entry before the first heartbeat.
        expect(toAgentInfo({ agent_id: "a", state: "starting" } as StatePatchAgent).state).toBe(
            "initializing",
        );
    });

    it("uses status when state is absent", () => {
        expect(toAgentInfo({ agent_id: "a", status: "stopped" } as StatePatchAgent).state).toBe("stopped");
    });

    it("copies optional metrics through to camelCase fields when present", () => {
        const out = toAgentInfo({
            agent_id: "a",
            name: "n",
            protected: true,
            messages_processed: 7,
            cost_usd: 1.5,
            uptime: 99,
            cpu: 12,
            mem: 34,
            task: "busy",
            agent_type: "dynamic",
        } as StatePatchAgent);
        expect(out).toMatchObject({
            protected: true,
            messagesProcessed: 7,
            costUsd: 1.5,
            uptime: 99,
            cpu: 12,
            mem: 34,
            task: "busy",
            agentType: "dynamic",
        });
    });

    it("omits optional fields that are not supplied", () => {
        const out = toAgentInfo({ agent_id: "a" } as StatePatchAgent);
        expect(out.messagesProcessed).toBeUndefined();
        expect(out.costUsd).toBeUndefined();
        expect(out.agentType).toBeUndefined();
    });

    it("carries the remote node through so reconcile won't evict remote agents", () => {
        // /api/actors returns local actors only; the node marks an agent as remote
        // so the REST reconcile (which excludes remotes) doesn't drop it.
        const out = toAgentInfo({ agent_id: "a", name: "remote-1", node: "rpi-test" } as StatePatchAgent);
        expect(out.node).toBe("rpi-test");
    });
});

describe("buildNameIndex", () => {
    it("indexes entries that carry a name by agent_id", () => {
        const items: LogFeedItem[] = [
            { type: "spawned", agent_id: "uuid-1", name: "Living Room Temp" },
            { type: "log", agent_id: "uuid-1", message: "27.3°C" },
        ];
        const index = buildNameIndex(items);
        expect(index.get("uuid-1")).toBe("Living Room Temp");
    });

    it("skips entries without an id or a name", () => {
        const items: LogFeedItem[] = [
            { type: "log", message: "no id" },
            { type: "log", agent_id: "uuid-2", message: "no name" },
        ];
        const index = buildNameIndex(items);
        expect(index.size).toBe(0);
    });

    it("prefers agentName when name is absent", () => {
        const items: LogFeedItem[] = [{ type: "spawned", agent_id: "uuid-3", agentName: "Kitchen" }];
        expect(buildNameIndex(items).get("uuid-3")).toBe("Kitchen");
    });
});

describe("mapLogFeedItem — an answer", () => {
    it("shows the pick as the person's chat row", () => {
        const item: LogFeedItem = {
            type: "answer",
            agent_id: "uuid-1",
            name: "hvac",
            option: "yes",
            timestamp: 5,
        };
        expect(mapLogFeedItem(item)).toEqual({
            type: "chat",
            label: "✓ yes",
            agentName: "hvac",
            timestamp: 5000,
            role: "user",
        });
    });

    it("replayed, says a close is a close, not the person's pick", () => {
        const item: LogFeedItem = {
            type: "answer",
            agent_id: "uuid-1",
            name: "flow",
            option: "the run ended",
            index: CLOSED_INDEX,
            timestamp: 5,
        };
        expect(mapLogFeedItem(item)?.label).toBe("closed: the run ended");
    });

    it("drops one with nothing picked", () => {
        expect(mapLogFeedItem({ type: "answer", agent_id: "uuid-1", timestamp: 5 })).toBeNull();
    });
});

describe("answerFeedItem", () => {
    it("names the pick and where it was made", () => {
        expect(
            answerFeedItem({
                id: "q1",
                agentId: "a1",
                option: "yes",
                index: 0,
                channel: "telegram",
                timestampMs: 7,
            }),
        ).toEqual({ type: "chat", label: "✓ yes (telegram)", agentName: "a1", timestamp: 7, role: "user" });
    });
});

describe("mapLogFeedItem", () => {
    it("attributes a nameless log entry via the resolver", () => {
        const item: LogFeedItem = { type: "log", agent_id: "uuid-1", message: "27.3°C", timestamp: 1 };
        const mapped = mapLogFeedItem(item, id => (id === "uuid-1" ? "Living Room Temp" : undefined));
        expect(mapped).toEqual({
            type: "chat",
            label: "27.3°C",
            agentName: "Living Room Temp",
            timestamp: 1000,
        });
    });

    it("falls back to the id-derived name when the resolver yields nothing", () => {
        const item: LogFeedItem = { type: "log", agent_id: "256e69fb-04f4", message: "hi" };
        const mapped = mapLogFeedItem(item);
        expect(mapped?.agentName).toBe("256e69fb-04f4");
    });

    it("prefers an explicit name on the item over the resolver", () => {
        const item: LogFeedItem = { type: "log", agent_id: "uuid-1", name: "Explicit", message: "hi" };
        const mapped = mapLogFeedItem(item, () => "From Resolver");
        expect(mapped?.agentName).toBe("Explicit");
    });

    it("maps a critical alert to an error row (matches the live-MQTT path)", () => {
        const item: LogFeedItem = { type: "alert", agent_id: "a", message: "meltdown", severity: "critical" };
        expect(mapLogFeedItem(item)?.type).toBe("alert-error");
    });

    it("maps a completed entry via the shared builder (matches the live path)", () => {
        const item: LogFeedItem = { type: "completed", agent_id: "a", name: "Worker", timestamp: 2 };
        expect(mapLogFeedItem(item)).toEqual({
            type: "spawn",
            label: "task completed",
            agentName: "Worker",
            timestamp: 2000,
        });
    });

    it("maps a stopped status via the shared builder, and drops non-stopped states", () => {
        const stopped: LogFeedItem = {
            type: "status",
            agent_id: "a",
            name: "Worker",
            status: { state: "stopped" },
            timestamp: 3,
        };
        expect(mapLogFeedItem(stopped)).toEqual({
            type: "stopped",
            label: "stopped",
            agentName: "Worker",
            timestamp: 3000,
        });
        const running: LogFeedItem = { type: "status", agent_id: "a", status: { state: "running" } };
        expect(mapLogFeedItem(running)).toBeNull();
    });

    it("drops a log entry with no message", () => {
        expect(mapLogFeedItem({ type: "log", agent_id: "uuid-1" })).toBeNull();
    });

    it("returns null for an unknown type", () => {
        expect(mapLogFeedItem({ type: "mystery", agent_id: "x" })).toBeNull();
    });
});

describe("buildMetricsUpdate", () => {
    const existing: AgentInfo = { id: "id1", name: "Agent One", state: "running", protected: true };

    it("preserves identity/state and copies only present fields", () => {
        const p = { agentId: "id1", costUsd: 1.5, messagesProcessed: 4 } as MetricsPayload;
        expect(buildMetricsUpdate(p, existing)).toEqual({
            id: "id1",
            name: "Agent One",
            state: "running",
            protected: true,
            costUsd: 1.5,
            messagesProcessed: 4,
        });
    });

    it("omits absent optional fields entirely (no undefined keys)", () => {
        const update = buildMetricsUpdate({ agentId: "id1" } as MetricsPayload, existing);
        expect("costUsd" in update).toBe(false);
        expect("uptime" in update).toBe(false);
        expect("messagesProcessed" in update).toBe(false);
        expect("inputTokens" in update).toBe(false); // non-LLM agents carry no tokens
        expect("outputTokens" in update).toBe(false);
    });

    it("carries LLM token counts when present", () => {
        const p = { agentId: "id1", inputTokens: 12480, outputTokens: 3210 } as MetricsPayload;
        const update = buildMetricsUpdate(p, existing);
        expect(update.inputTokens).toBe(12480);
        expect(update.outputTokens).toBe(3210);
    });
});

describe("live MQTT event feed builders", () => {
    it("heartbeatFeedItem maps to a heartbeat row at the payload timestamp", () => {
        const p = { agentName: "a1", timestampMs: 100 } as HeartbeatPayload;
        expect(heartbeatFeedItem(p)).toEqual({
            type: "heartbeat",
            label: "heartbeat",
            agentName: "a1",
            timestamp: 100,
        });
    });

    it("spawn uses the agent type, falling back to 'agent' on empty string", () => {
        expect(spawnTypeLabel({ agentType: "worker" } as SpawnPayload)).toBe("worker");
        expect(spawnTypeLabel({ agentType: "" } as SpawnPayload)).toBe("agent");
        const p = { agentName: "a", agentType: "", timestampMs: 5 } as SpawnPayload;
        expect(spawnFeedItem(p)).toEqual({
            type: "spawn",
            label: "spawned (agent)",
            agentName: "a",
            timestamp: 5,
        });
    });

    it("alertKind: error AND critical → error (feed + toast); warning/info/unknown → warning", () => {
        expect(alertKind("error")).toBe("alert-error");
        expect(alertKind("critical")).toBe("alert-error"); // critical is the most severe, never a warning
        expect(alertKind("warning")).toBe("alert-warning");
        expect(alertKind("info")).toBe("alert-warning");
        expect(alertKind(undefined)).toBe("alert-warning");
    });

    it("alertFeedItem builds a row, defaulting a missing message/agent", () => {
        const p = { severity: "error", message: "boom", agentName: "mon", timestampMs: 9 } as AlertPayload;
        expect(alertFeedItem(p)).toEqual({
            type: "alert-error",
            label: "boom",
            agentName: "mon",
            timestamp: 9,
        });
        const bare = { severity: "warning", timestampMs: 3 } as unknown as AlertPayload;
        expect(alertFeedItem(bare)).toEqual({
            type: "alert-warning",
            label: "",
            agentName: "system",
            timestamp: 3,
        });
    });

    it("chatFeedItem says whom a message was to, unless it was the person", () => {
        const toUser = { from: "a1", to: "user", content: "hi", timestampMs: 7 } as ChatMessage;
        const toAgent = { from: "a1", to: "worker", content: "do it", timestampMs: 8 } as ChatMessage;

        expect(chatFeedItem(toUser)).toEqual({ type: "chat", label: "hi", agentName: "a1", timestamp: 7 });
        expect(chatFeedItem(toAgent).label).toBe("→ worker: do it");
    });

    it("stoppedFeedItem stamps the provided time", () => {
        expect(stoppedFeedItem({ agentName: "a" } as StatusPayload, 42)).toEqual({
            type: "stopped",
            label: "stopped",
            agentName: "a",
            timestamp: 42,
        });
    });

    it("qaFlagFeedItem formats category/excerpt and attributes to the qa-agent", () => {
        const p = { category: "safety", excerpt: "bad", from: "writer", timestampMs: 11 } as QaFlagPayload;
        expect(qaFlagFeedItem(p)).toEqual({
            type: "qa-flag",
            label: "[safety] bad",
            agentName: "qa-agent ← writer",
            timestamp: 11,
        });
    });

    it("logMessage prefers message, then text, then empty", () => {
        expect(logMessage({ message: "m", text: "t" } as LogPayload)).toBe("m");
        expect(logMessage({ text: "t" } as LogPayload)).toBe("t");
        expect(logMessage({} as LogPayload)).toBe("");
    });

    it("logFeedItem returns an item only for non-empty messages", () => {
        expect(logFeedItem({ agentName: "a", message: "hello" } as LogPayload, 50)).toEqual({
            type: "chat",
            label: "hello",
            agentName: "a",
            timestamp: 50,
        });
        expect(logFeedItem({ agentName: "a" } as LogPayload)).toBeNull();
    });

    it("completedFeedItem renders a task-completed row", () => {
        expect(completedFeedItem({ agentName: "a" }, 8)).toEqual({
            type: "spawn",
            label: "task completed",
            agentName: "a",
            timestamp: 8,
        });
    });

    it("nodeHeartbeatFeedItem pluralises the agent count", () => {
        const label = (agents: string[]) =>
            nodeHeartbeatFeedItem({ node: "n", agents } as NodeHeartbeatPayload, true, 1).label;

        expect(label(["x"])).toBe("node online · 1 agent");
        expect(label(["x", "y"])).toBe("node online · 2 agents");
        expect(label([])).toBe("node online · 0 agents");
    });

    it("nodeHeartbeatFeedItem makes a node coming online news, and every report after a heartbeat", () => {
        const payload = { node: "rpi", agents: ["flic"] } as NodeHeartbeatPayload;

        expect(nodeHeartbeatFeedItem(payload, true, 1)).toEqual({
            type: "health",
            label: "node online · 1 agent",
            agentName: "rpi",
            timestamp: 1,
        });
        expect(nodeHeartbeatFeedItem(payload, false, 2)).toEqual({
            type: "heartbeat",
            label: "heartbeat · 1 agent",
            agentName: "rpi",
            timestamp: 2,
        });
    });
});

describe("reconcileActorList", () => {
    const actor = (id: string, name?: string): AgentInfo => ({ id, name: name ?? id }) as AgentInfo;

    it("drops agents the deletion guard suppresses", () => {
        const out = reconcileActorList([actor("a"), actor("b"), actor("c")], id => id === "b");
        expect(out.map(a => a.id)).toEqual(["a", "c"]);
    });

    it("resolves a display name for each surviving agent", () => {
        const [a] = reconcileActorList([actor("agent-Catalog-1a2b", "")], () => false);
        expect(a?.name).toBe(resolveAgentName("", "agent-Catalog-1a2b"));
    });

    it("reads each listed state as every other path does", () => {
        // The list arrives as the server's JSON: a state there is a plain string.
        const listed = (state: string): AgentInfo =>
            ({ id: state, name: state, state }) as unknown as AgentInfo;
        const out = reconcileActorList(
            [listed("failed"), listed("idle"), listed("starting"), listed("unknown")],
            () => false,
        );
        expect(out.map(a => a.state)).toEqual([{ failed: "" }, "initializing", "initializing", "running"]);
    });

    it("keeps an empty list empty and never mutates the input element", () => {
        expect(reconcileActorList([], () => false)).toEqual([]);
        const src = actor("x", "X");
        reconcileActorList([src], () => false);
        expect(src.name).toBe("X"); // spread copy, not in-place
    });
});

describe("feedSeedItem", () => {
    it("converts the server's Unix seconds to ms", () => {
        expect(feedSeedItem({ label: "hi", agentName: "a", timestamp: 1700000000 })).toEqual({
            type: "chat",
            label: "hi",
            agentName: "a",
            timestamp: 1700000000000,
            role: undefined,
        });
    });

    it("falls back to now when the timestamp is missing or zero", () => {
        const before = Date.now();
        const item = feedSeedItem({ label: "x", agentName: "a", timestamp: 0 });
        expect(item.timestamp).toBeGreaterThanOrEqual(before);
        expect(feedSeedItem({ label: "x", agentName: "a" }).timestamp).toBeGreaterThanOrEqual(before);
    });

    it("passes the role through", () => {
        expect(feedSeedItem({ label: "x", agentName: "a", timestamp: 1, role: "user" }).role).toBe("user");
    });
});

describe("rawFeedItem", () => {
    it("returns null for non-agent and unmapped topics", () => {
        expect(rawFeedItem("system/health", {})).toBeNull();
        expect(rawFeedItem("homeassistant/state_changes/light/k", {})).toBeNull();
        expect(rawFeedItem("agents/abc/detections", { count: 3 })).toBeNull();
    });

    it("builds an actuation row with the first action and a count of the rest", () => {
        const item = rawFeedItem(
            "agents/abc/actuations",
            {
                automation_id: "hallway",
                actions: [
                    { domain: "light", service: "turn_on", entity_id: "light.hallway" },
                    { domain: "switch", service: "turn_off", entity_id: "switch.fan" },
                ],
            },
            undefined,
            1000,
        );
        expect(item).toMatchObject({ type: "health", timestamp: 1000 });
        expect(item?.label).toContain("hallway");
        expect(item?.label).toContain("light.turn_on light.hallway");
        expect(item?.label).toContain("+1");
    });

    it("falls back to a count when the payload carries no usable action", () => {
        // The payload is raw MQTT JSON, so `actions` may be absent, the wrong
        // type, or hold entries that are not objects. None of that should throw
        // or produce an empty label.
        const notArray = rawFeedItem("agents/abc/actuations", { actions: "nope" }, undefined, 1);
        expect(notArray?.label).toContain("0 actions");

        // A non-object entry coerces every field to "": formatting it anyway
        // gives ".", which is truthy and would suppress this count.
        const notObjects = rawFeedItem("agents/abc/actuations", { actions: [42] }, undefined, 1);
        expect(notObjects?.label).toBe("actuated · 1 action");

        // Partial data still beats a count — one known field is worth showing.
        const partial = rawFeedItem(
            "agents/abc/actuations",
            { actions: [{ entity_id: "light.k" }] },
            undefined,
            1,
        );
        expect(partial?.label).toContain("light.k");
    });

    it("omits the automation prefix when the payload has none", () => {
        const item = rawFeedItem(
            "agents/abc/actuations",
            { actions: [{ domain: "light", service: "turn_on", entity_id: "light.k" }] },
            undefined,
            1,
        );
        expect(item?.label).toBe("actuated · light.turn_on light.k");
        expect(item?.label).not.toContain("+"); // a lone action has no remainder
    });

    it("surfaces an anomaly only when anomaly === true", () => {
        expect(rawFeedItem("agents/abc/anomaly", { anomaly: false, value: 5 })).toBeNull();
        const item = rawFeedItem(
            "agents/abc/anomaly",
            { anomaly: true, value: 142.3, zscore: 4.12 },
            undefined,
            2000,
        );
        expect(item).toMatchObject({ type: "alert-warning", timestamp: 2000 });
        expect(item?.label).toContain("value 142.3");
        expect(item?.label).toContain("z 4.1");
    });

    it("resolves the agent name via the resolver, else an id-derived fallback", () => {
        const named = rawFeedItem("agents/xyz/anomaly", { anomaly: true }, id =>
            id === "xyz" ? "sensor-agent" : undefined,
        );
        expect(named?.agentName).toBe("sensor-agent");
        expect(rawFeedItem("agents/abcdef1234/anomaly", { anomaly: true })?.agentName).toBeTruthy();
    });
});
