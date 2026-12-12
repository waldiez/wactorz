# SPDX-License-Identifier: Apache-2.0
"""A broker account per node, and the access list that pens each one in.

One shared account is what makes a stolen node worth stealing: it holds the
server's own credentials, so it can publish anything the server can -- another
node's spawn included. Signing already stops a forged command being acted on;
this stops it being sent, and stops a node reading or disrupting what belongs to
another.

Each node gets its own account, named after the node. The password is derived
from the same secret the signing keys come from, under a context of its own, so
nothing new is stored and a leaked password file says nothing about a signing
key. ``/deploy`` writes the password into the node's ``.env``, the channel that
is authenticated before any of this exists.

The access list is generated for the brokers Wactorz provides (compose, and the
add-on's embedded broker), and it is an allow-list. A node account may use, each
under the install's namespace when one is set (`wactorz.core.topics`):

- its own ``nodes/<name>/#`` -- its control topics and its reports. Another node's
  tree is simply not named, so a node can neither drive nor impersonate nor
  watch another;
- ``agents/#``, the traffic every host's agents share -- status, logs, chat,
  manifests, tasks by name and their replies -- except ``agents/+/commands``,
  which stops server-side agents (a node's own are stopped through its own
  ``nodes/<name>/stop``);
- ``main/llm_request``, ``main/history_request`` and ``main/reply/#``, to write
  only: it asks main's model, reads main's stored history, and answers the tasks
  main sends, and reads none of them, so it cannot watch what other nodes answer
  or learn a reply topic to forge into;
- what library agents on a node publish and read about themselves: a
  pipeline's tick (``pipelines/#``), a model's drift alarm (``models/+/drift``),
  read as well as written since a rule on the node may act on it, and what a
  model on trial answers (``shadow/#``);
- the data topics agents use by convention (`NODE_TOPICS`), and whatever
  ``WACTORZ_NODE_TOPICS`` adds. These are the world's and are never under a
  namespace;
- an extension's own ``extensions/<name>/#``, read and written, for each
  extension ``WACTORZ_NODE_EXTENSION_TOPICS`` names, and no other: one granted
  extension does not open another's, and none is open by default. Agent code picks its own topics, so one outside these is refused
  by the broker, silently, until its prefix is added: that is the price of a
  stolen node not reaching ``zigbee2mqtt/`` or anything else that shares the
  broker.

A namespace is enforced only where this list is: on a broker Wactorz does not
run, two installs that share it are kept apart by their topics alone.

The accounts with the whole broker are named too: the server's own, and those
``WACTORZ_BROKER_ACCOUNTS`` lists (Home Assistant's, zigbee2mqtt's). Mosquitto
gives an account the file does not mention no access at all, which is what makes
this an allow-list and also why those have to be listed.

With no nodes there is nobody to pen in, and the list is the open commons: every
account keeps everything, so an install without nodes is not asked to list its
other accounts.

A ``deny`` beats every allow whatever order the file is in; that, and the rest of
how mosquitto reads this file, is checked against a real broker in
``tests/broker``.
"""

import base64
import hashlib
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from .node_signing import derive
from .topics import (
    EXTENSIONS,
    OWN_ROOTS,
    WORLD_ROOTS,
    agent_topic,
    extension_topic,
    main_topic,
    model_topic,
    node_topic,
    pipeline_topic,
    root_prefix,
    shadow_topic,
)

#: The generated files, beside the certificates a broker of ours also reads.
PASSWORD_FILE = "node_passwd"  # noqa: S105  # a file name, not a password
ACL_FILE = "acl"

#: Prefixed to a node's name when its password, and that password's salt, are
#: derived. Separate from the signing key's context on purpose: see `derive`.
_PASSWORD_CONTEXT = b"wactorz-node-broker-v1:"
_SALT_CONTEXT = b"wactorz-node-broker-salt-v1:"

#: How mosquitto stores a password: PBKDF2-SHA512, the iteration count in the line.
#: Its own default, low because these passwords are generated and long.
_HASH_ITERATIONS = 101
_HASH_LENGTH = 64
_SALT_LENGTH = 12

#: How mosquitto-go-auth stores a password, which is what the official Mosquitto
#: add-on runs. Its defaults, read from its source: PBKDF2-SHA512, the iteration
#: count and key length carried in the line. Its `logins:` option takes one of
#: these with `password_pre_hashed: true`.
_GO_AUTH_ITERATIONS = 100000
_GO_AUTH_SALT_LENGTH = 16
_GO_AUTH_KEY_LENGTH = 32

#: The data topics a node's agents may use without anything being configured:
#: the prefixes the prompts teach and the catalogue agents publish under, and
#: Home Assistant's state changes to read. `WACTORZ_NODE_TOPICS` adds to these.
NODE_TOPICS: tuple[tuple[str, str], ...] = (
    ("custom/#", "readwrite"),
    ("sensors/#", "readwrite"),
    ("home/#", "readwrite"),
    ("schedule/#", "readwrite"),
    ("homeassistant/state_changes/#", "read"),
)


def _reaches_a_fence(topic: str) -> bool:
    """Whether the filter ``topic`` reaches into topics the access list keeps from nodes.

    The fences are Wactorz's own roots: a filter under one would take the fence
    down for every node. Read off the filter itself, since another install's
    namespace on the broker is not known here: a first level that is an own
    root, ``#`` or ``$``; a second level naming an own root under anything but a
    world root (``other/agents/#``, while ``home/system/#`` is only a word); and a
    first-level ``+`` followed by ``+`` or ``#``, which reaches every namespace.
    ``zigbee2mqtt/#`` stays allowed, so a filter whose first level is another
    install's namespace cannot be told from one that is not.
    """
    levels = topic.split("/")
    first = levels[0]
    if first in ("#", *OWN_ROOTS) or first.startswith("$"):
        return True
    second = levels[1] if len(levels) > 1 else ""
    if first not in WORLD_ROOTS and second in OWN_ROOTS:
        return True
    return first == "+" and second in ("+", "#")


#: What a topic filter in a setting may not contain: it is written into the
#: access list as it is, one rule per line.
_UNSAFE_IN_TOPIC = re.compile(r"[\s\x00]")

#: What a node's name may not contain. `+` and `#` are MQTT wildcards and are
#: refused in a username by mosquitto itself; `/` separates topic levels; `:`
#: separates the fields of a password file line, and whitespace ends them.
_FORBIDDEN = re.compile(r"[+#:/\s]")

_HEADER = (
    "# Generated by Wactorz from its node list -- do not edit.\n"
    "# It is written again whenever the nodes change.\n"
)

#: The list when there is no node: every account, named or not, keeps the whole
#: broker. `pattern`, not `topic`: a `topic` line outside a `user` block reaches
#: anonymous clients only. Mosquitto warns that the pattern names no client,
#: which is expected. $SYS is not covered by an ordinary rule.
_OPEN_COMMONS = (
    "\n# No node is deployed, so there is nobody to pen in: every account keeps the\n"
    "# whole broker.\n"
    "pattern readwrite #\n"
    "pattern read $SYS/#\n"
)


def name_error(node: str) -> str | None:
    """Why ``node`` cannot name a broker account, or None if it can.

    Loud rather than skipped: a node whose name cannot be an account would
    otherwise be deployed with credentials no broker has, and fail to connect
    with nothing saying why.
    """
    if not node or node.strip() != node:
        return f"Node name {node!r} is empty or padded with whitespace."
    bad = sorted(set(_FORBIDDEN.findall(node)))
    if bad:
        return (
            f"Node name {node!r} contains {' and '.join(repr(c) for c in bad)}, which cannot "
            "appear in a broker account name. Rename the node and deploy it again."
        )
    return None


def password(node: str) -> str:
    """The broker password ``node`` is given, derived rather than stored."""
    raw = derive(_PASSWORD_CONTEXT, node)
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def password_line(node: str) -> str:
    """One mosquitto password-file line for ``node``.

    The salt is derived as well, so the same nodes always produce the same file:
    a broker watching it for changes reloads when the node list changes, and not
    every time the file is written again.
    """
    salt = derive(_SALT_CONTEXT, node)[:_SALT_LENGTH]
    hashed = hashlib.pbkdf2_hmac(
        "sha512", password(node).encode("ascii"), salt, _HASH_ITERATIONS, dklen=_HASH_LENGTH
    )
    return (
        f"{node}:$7${_HASH_ITERATIONS}${base64.b64encode(salt).decode('ascii')}"
        f"${base64.b64encode(hashed).decode('ascii')}"
    )


def password_file_text(nodes: Iterable[str]) -> str:
    """The password file for ``nodes``, for a broker to read beside its own accounts."""
    return "".join(f"{password_line(node)}\n" for node in _checked(nodes))


def parse_node_topics(raw: str) -> list[tuple[str, str]]:
    """The data topics a setting adds for nodes, as (filter, access) pairs.

    Comma-separated topic filters; one prefixed ``read:`` may be read and not
    written. Raises ``ValueError`` for one that could not be a rule, or that
    would open one of the fences the list exists to keep.
    """
    topics: list[tuple[str, str]] = []
    for part in raw.split(","):
        entry = part.strip()
        if not entry:
            continue
        access = "readwrite"
        if entry.startswith("read:"):
            access, entry = "read", entry[len("read:") :].strip()
        problem = _topic_error(entry)
        if problem:
            raise ValueError(problem)
        topics.append((entry, access))
    return topics


class ExtensionNameError(ValueError):
    """A name in ``WACTORZ_NODE_EXTENSION_TOPICS`` that cannot be one topic level."""

    def __init__(self, name: str) -> None:
        super().__init__(
            f"WACTORZ_NODE_EXTENSION_TOPICS names {name!r}, which is not an extension's name: "
            "one topic level, with no '/', '+', '#', '$' or whitespace."
        )


def parse_extension_topics(raw: str) -> list[tuple[str, str]]:
    """The extensions' own topics a setting grants nodes, as (filter, access) pairs.

    Comma-separated extension names, each granting ``extensions/<name>/#`` read
    and written. Raises `ExtensionNameError` (a ``ValueError``) for a name that
    could reach past its own subtree.
    """
    topics: list[tuple[str, str]] = []
    for part in raw.split(","):
        name = part.strip()
        if not name:
            continue
        if _UNSAFE_IN_TOPIC.search(name) or any(c in name for c in "/+#$"):
            raise ExtensionNameError(name)
        topics.append((extension_topic(name, "#"), "readwrite"))
    return list(dict.fromkeys(topics))


def parse_accounts(raw: str) -> list[str]:
    """The account names a setting lists, comma-separated."""
    return [name.strip() for name in raw.split(",") if name.strip()]


def _topic_error(topic: str) -> str | None:
    """Why ``topic`` cannot be a data topic for nodes, or None if it can."""
    if not topic or _UNSAFE_IN_TOPIC.search(topic):
        return f"Topic filter {topic!r} is empty or contains whitespace."
    if "#" in topic[:-1] or (topic.endswith("#") and topic != "#" and not topic.endswith("/#")):
        return f"Topic filter {topic!r} uses '#' somewhere other than as its last level."
    if _reaches_a_fence(topic):
        roots = ", ".join(f"{root}/" for root in OWN_ROOTS)
        return (
            f"Topic filter {topic!r} would give every node what the access list keeps from "
            f"it: a data topic may not be '#', start with $, or reach {roots} -- at the first "
            "level, or under another install's namespace. An extension's own topics are "
            "granted by its name, in WACTORZ_NODE_EXTENSION_TOPICS."
        )
    return None


def _node_rule_groups(
    node: str, node_topics: Iterable[tuple[str, str]]
) -> list[tuple[str, list[tuple[str, str]]]]:
    """What ``node`` may use, as the access list writes it: each group's comment and its rules.

    A rule is ``(access, filter)``, the access one of ``readwrite``, ``read``,
    ``write`` and ``deny``. The file a broker reads and the answer main gives
    about a topic (`node_may`) both come from here, so they cannot part ways.

    ``node_topics`` carries the granted extensions' topics too; they get a group of
    their own, written only when there is one, so an install that grants none
    gets the same file as before.
    """
    extension_prefix = root_prefix(EXTENSIONS)
    granted = [(t, a) for t, a in node_topics if t.startswith(extension_prefix)]
    data = [(t, a) for t, a in node_topics if not t.startswith(extension_prefix)]
    groups = [
        ("Its own control topics and reports.", [("readwrite", node_topic(node, "#"))]),
        (
            "What every host's agents share, except the commands that stop the server's.",
            [("readwrite", agent_topic("#")), ("deny", agent_topic("+", "commands"))],
        ),
        (
            "Asking main's model and history, and answering main's tasks: written, never read.",
            [
                ("write", main_topic("llm_request")),
                ("write", main_topic("history_request")),
                ("write", main_topic("reply", "#")),
            ],
        ),
        (
            "What library agents here publish and read about themselves: a pipeline's\n"
            "# tick, a model's drift alarm, and what a model on trial answers.",
            [
                ("readwrite", pipeline_topic("#")),
                ("readwrite", model_topic("+", "drift")),
                ("readwrite", shadow_topic("#")),
            ],
        ),
        ("Data its agents publish and read.", [(access, topic) for topic, access in data]),
    ]
    if granted:
        groups.append(
            (
                "The extensions granted to nodes (WACTORZ_NODE_EXTENSION_TOPICS): each one's\n"
                "# own topics, read and written.",
                [(access, topic) for topic, access in granted],
            )
        )
    return groups


def node_rules(
    node: str, node_topics: Iterable[tuple[str, str]] = NODE_TOPICS
) -> list[tuple[str, str]]:
    """The rules the access list gives ``node``, as ``(access, filter)`` pairs in the file's order."""
    return [rule for _comment, rules in _node_rule_groups(node, node_topics) for rule in rules]


def filter_covers(rule: str, topic: str) -> bool:
    """Whether everything the topic or filter ``topic`` names is within the filter ``rule``.

    A plain topic is covered when it matches. A filter is covered when every
    topic it could match does: ``sensors/+/temp`` is within ``sensors/#``, and
    ``sensors/#`` is not within ``sensors/+``.
    """
    wanted = rule.split("/")
    levels = topic.split("/")
    for index, part in enumerate(wanted):
        if part == "#":
            return True
        if index >= len(levels):
            return False
        level = levels[index]
        if level == "#" or (part != "+" and part != level):
            return False
    return len(wanted) == len(levels)


def node_may(
    node: str,
    use: Literal["publish", "subscribe"],
    topic: str,
    node_topics: Iterable[tuple[str, str]] = NODE_TOPICS,
) -> bool:
    """Whether the access list lets ``node`` publish to ``topic``, or subscribe to it.

    ``topic`` is as it goes on the wire. For a subscription it may be a filter,
    shared (``$share/<group>/...``) or not, and is allowed when a rule covers
    all of it. A ``deny`` that covers it beats every allow.
    """
    if use == "subscribe" and topic.startswith("$share/"):
        topic = topic.split("/", 2)[2] if topic.count("/") >= 2 else ""
    needed = "write" if use == "publish" else "read"
    allowed = False
    for access, rule in node_rules(node, node_topics):
        if not filter_covers(rule, topic):
            continue
        if access == "deny":
            return False
        allowed = allowed or access in ("readwrite", needed)
    return allowed


def node_topic_addable(topic: str) -> bool:
    """Whether ``WACTORZ_NODE_TOPICS`` could name ``topic``: it is none of what nodes are kept from."""
    return _topic_error(topic) is None


def acl_text(
    nodes: Iterable[str],
    full_access: Iterable[str] = (),
    node_topics: Iterable[tuple[str, str]] = NODE_TOPICS,
) -> str:
    """The access list: what each node may use, and the accounts with the whole broker.

    ``full_access`` names the server's own account and any other that shares the
    broker; ``node_topics`` is what every node's agents may use for data.
    """
    names = _checked(nodes)
    if not names:
        return _HEADER + _OPEN_COMMONS
    trusted = [account for account in _checked(full_access) if account not in names]
    blocks = [_HEADER]
    if trusted:
        blocks.append(
            "\n# The accounts with the whole broker: the server's own, and those listed in\n"
            "# WACTORZ_BROKER_ACCOUNTS. An account this file does not name has no access.\n"
            "# $SYS is the broker's own statistics, which no ordinary rule covers and the\n"
            "# compose broker's health check reads.\n"
        )
        blocks.extend(
            f"user {account}\ntopic readwrite #\ntopic read $SYS/#\n" for account in trusted
        )
    else:
        blocks.append(
            "\n# The server connects with no account, so the whole broker goes to clients\n"
            "# that give none: a `topic` line outside a `user` block reaches only those.\n"
            "topic readwrite #\ntopic read $SYS/#\n"
        )
    data = tuple(node_topics)
    for node in names:
        blocks.append(f"\nuser {node}\n")
        for comment, rules in _node_rule_groups(node, data):
            blocks.append(f"# {comment}\n")
            blocks.extend(f"topic {access} {topic}\n" for access, topic in rules)
    return "".join(blocks)


def home_assistant_login(node: str) -> str:
    """``node``'s password, hashed the way the official Mosquitto add-on stores one."""
    salt = derive(_SALT_CONTEXT, node)[:_GO_AUTH_SALT_LENGTH]
    hashed = hashlib.pbkdf2_hmac(
        "sha512",
        password(node).encode("ascii"),
        salt,
        _GO_AUTH_ITERATIONS,
        dklen=_GO_AUTH_KEY_LENGTH,
    )
    return (
        f"PBKDF2$sha512${_GO_AUTH_ITERATIONS}${base64.b64encode(salt).decode('ascii')}"
        f"${base64.b64encode(hashed).decode('ascii')}"
    )


def home_assistant_logins(nodes: Iterable[str]) -> str:
    """The `logins:` block for the official Mosquitto add-on, to paste into its options.

    Written out rather than applied: that add-on keeps its own accounts, and no
    add-on may edit another's configuration. Its access lists cannot be enforced
    from outside either -- its authentication plugin answers first -- so this is
    accounts alone: a stolen node's credentials can be revoked, but the broker will
    not keep one node out of another's topics.
    """
    lines = [
        "# Generated by Wactorz from its deploy targets -- paste into the Mosquitto\n",
        "# add-on's configuration, keeping any logins already there.\n",
        "logins:\n",
    ]
    for node in _checked(nodes):
        lines.append(
            f"  - username: {node}\n"
            f'    password: "{home_assistant_login(node)}"\n'
            f"    password_pre_hashed: true\n"
        )
    return "".join(lines)


def write_files(
    directory: Path,
    nodes: Iterable[str],
    full_access: Iterable[str] = (),
    node_topics: Iterable[tuple[str, str]] = NODE_TOPICS,
) -> bool:
    """Write both files for ``nodes``; True when either changed.

    The answer is what tells a broker to read them again, so it is the file's
    content that decides it, not the fact that they were written.
    """
    names = _checked(nodes)
    acl = acl_text(names, full_access, node_topics)
    directory.mkdir(parents=True, exist_ok=True)
    written = [
        _write_private(directory / PASSWORD_FILE, password_file_text(names)),
        _write_private(directory / ACL_FILE, acl),
    ]
    return any(written)


def _checked(nodes: Iterable[str]) -> list[str]:
    """The node names, sorted, refusing any that cannot be an account."""
    names = sorted(set(nodes))
    for node in names:
        problem = name_error(node)
        if problem:
            raise ValueError(problem)
    return names


def _write_private(path: Path, text: str) -> bool:
    """Write ``text`` readable by its owner only, and say whether it changed.

    Mosquitto refuses a password file others can read, and warns about an access
    list; these hold what a node authenticates with, so both are 0600.
    """
    data = text.encode("utf-8")
    try:
        if path.read_bytes() == data:
            return False
    except OSError:
        pass
    staging = path.with_name(f".{path.name}.tmp")
    staging.unlink(missing_ok=True)
    fd = os.open(staging, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    staging.replace(path)
    return True
