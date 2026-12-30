/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Removing an offline node, from the button on its card.
 */
import type { AgentStore } from "../../agents/AgentStore";
import { requestNodeRemoval } from "../../io/nodesApi";
import { confirmDialog } from "../shell/confirmDialog";
import { sayRefusal } from "../shell/mutate";
import type { OverviewData } from "./overviewData";

/** Ask, naming the agents that go with it; then have the server remove `name`, and take it off the page. */
export async function removeNode(
    name: string,
    btn: HTMLButtonElement,
    data: OverviewData,
    store: AgentStore,
): Promise<void> {
    const kept = data.listings.get(name)?.kept ?? [];
    const agents = kept.length > 0 ? ` Its agents are deleted with it: ${kept.join(", ")}.` : "";
    const confirmed = await confirmDialog({
        title: "Remove node?",
        message: `Remove ${name} for good?${agents} This cannot be undone. Nothing on the machine itself is erased.`,
        confirmLabel: "Remove node",
    });
    if (!confirmed) {
        return;
    }
    btn.disabled = true;
    const got = await requestNodeRemoval(name);
    btn.disabled = false;
    if (got.ok) {
        data.forget(name);
        store.removeNode(name);
        // The list from before says nothing of a node that reports again from here on.
        await data.refreshListings();
    } else {
        sayRefusal(got, `Couldn't remove ${name}`, `Unconfirmed: removing ${name}`);
    }
}
