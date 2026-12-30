/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Asking the server to change a node.
 */
import { apiUrl, requestJson, type Answer } from "./api";

/** Remove an offline node, `DELETE /api/nodes/{node}`: its agents, by name, go with it. */
export function requestNodeRemoval(name: string): Promise<Answer<{ removed: string[] } | null>> {
    return requestJson(apiUrl(`/api/nodes/${encodeURIComponent(name)}`), { method: "DELETE" });
}
