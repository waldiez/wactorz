# SPDX-License-Identifier: Apache-2.0
"""Extensions' own topics: one root, `extensions/<name>/...`, owned like Wactorz's own.

An extension publishes what it says about itself under its own subtree. Owned
means the install's namespace goes in front, so two installs on a broker keep
theirs apart, and the access list fences it from nodes. A node is let in one
extension at a time (``WACTORZ_NODE_EXTENSION_TOPICS``), never into all of them:
reading every extension's events, or forging one's, is what a stolen node must
not get. That mosquitto reads the rules this way is asked of a real broker in
`tests/broker/test_access_list.py`.
"""

from dataclasses import replace

import pytest

from wactorz import broker_files, config
from wactorz.core import broker_accounts, topics


class TestTheRoot:
    def test_an_extensions_topics_are_built_in_one_place(self) -> None:
        assert topics.extension_topic("waldiez", "flow-1", "turns") == (
            "extensions/waldiez/flow-1/turns"
        )

    def test_they_go_under_the_namespace(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(topics, "NAMESPACE", "lab")

        assert topics.extension_topic("waldiez", "turns") == "lab/extensions/waldiez/turns"
        # A panel or a program that writes the bare form gets it as it travels, and back.
        assert topics.wire_topic("extensions/waldiez/turns") == "lab/extensions/waldiez/turns"
        assert topics.display_topic("lab/extensions/waldiez/turns") == "extensions/waldiez/turns"

    def test_its_name_cannot_be_a_namespace(self) -> None:
        problem = topics.namespace_error("extensions")

        assert problem is not None
        assert "topic root" in problem


class TestGrantingNodes:
    def test_each_name_grants_its_own_subtree(self) -> None:
        granted = broker_accounts.parse_extension_topics("waldiez, other ,waldiez")

        assert granted == [
            ("extensions/waldiez/#", "readwrite"),
            ("extensions/other/#", "readwrite"),
        ]

    def test_nothing_is_granted_by_default(self) -> None:
        assert broker_accounts.parse_extension_topics("") == []

    @pytest.mark.parametrize("name", ["#", "+", "waldiez/#", "a/b", "$SYS", "two words"])
    def test_a_name_that_could_reach_past_its_subtree_is_refused(self, name: str) -> None:
        with pytest.raises(ValueError, match="not an extension's name"):
            broker_accounts.parse_extension_topics(name)

    @pytest.mark.parametrize("topic", ["extensions/#", "extensions/waldiez/#", "lab/extensions/#"])
    def test_the_data_topic_setting_cannot_open_them(self, topic: str) -> None:
        with pytest.raises(ValueError, match="WACTORZ_NODE_EXTENSION_TOPICS"):
            broker_accounts.parse_node_topics(topic)


class TestTheAccessList:
    def _granting(self, names: str) -> list[tuple[str, str]]:
        return [*broker_accounts.NODE_TOPICS, *broker_accounts.parse_extension_topics(names)]

    def test_granting_none_writes_the_same_file(self) -> None:
        # The broker reloads when the file changes; an install that grants
        # nothing must not see it change.
        before = broker_accounts.acl_text(["rpi"], ["wactorz"])

        assert broker_accounts.acl_text(["rpi"], ["wactorz"], self._granting("")) == before

    def test_a_granted_extension_has_a_group_of_its_own(self) -> None:
        text = broker_accounts.acl_text(["rpi"], ["wactorz"], self._granting("waldiez"))
        block = text.split("user rpi\n", 1)[1]

        assert "WACTORZ_NODE_EXTENSION_TOPICS" in block
        assert "topic readwrite extensions/waldiez/#" in block

    def test_main_answers_for_the_granted_one_only(self) -> None:
        granted = self._granting("waldiez")

        assert broker_accounts.node_may("rpi", "publish", "extensions/waldiez/f/turns", granted)
        assert broker_accounts.node_may("rpi", "subscribe", "extensions/waldiez/#", granted)
        assert not broker_accounts.node_may("rpi", "publish", "extensions/other/x", granted)
        assert not broker_accounts.node_may("rpi", "subscribe", "extensions/#", granted)

    def test_the_setting_reaches_every_node_through_the_server(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        patched = replace(config.CONFIG, node_extension_topics="waldiez")
        monkeypatch.setattr(broker_files, "CONFIG", patched)

        assert ("extensions/waldiez/#", "readwrite") in broker_files.node_data_topics()
