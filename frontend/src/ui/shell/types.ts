/**
 * SPDX-License-Identifier: Apache-2.0
 */
/** Shared dashboard types. */

import type { IconName } from "./icons";

/** View identifier — core views are predefined, extensions register custom ones. */
export type View = string;

/** Built-in views that are always present. Settings always renders last. */
export const BUILTIN_VIEWS: { key: View; label: string; icon: IconName }[] = [
    { key: "overview", label: "Overview", icon: "grid" },
    { key: "chat", label: "Chat", icon: "chat" },
    { key: "wiring", label: "Wiring", icon: "wiring" },
    { key: "feed", label: "Feed", icon: "list" },
    { key: "models", label: "Models", icon: "models" },
    { key: "code", label: "Code", icon: "code" },
    { key: "inbox", label: "Inbox", icon: "inbox" },
];
export const SETTINGS_VIEW = { key: "settings" as View, label: "Settings", icon: "settings" as IconName };
