"""Tests for preference routes — broadcast on change and reset."""

from unittest.mock import MagicMock, patch

import pytest
from flask import Flask
from flask_babel import Babel

from pikaraoke.lib.auth import install_auth_gate
from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.lib.queue_manager import QueueManager
from pikaraoke.routes.preferences import preferences_bp
from tests.conftest import StubAdminAuth, record_events

ROUTE_PREFIX = "pikaraoke.routes.preferences"


@pytest.fixture
def app():
    test_app = Flask(__name__)
    test_app.secret_key = "test"
    test_app.config["ADMIN_AUTH"] = StubAdminAuth(admin=True)
    Babel(test_app)
    test_app.register_blueprint(preferences_bp)
    install_auth_gate(test_app)
    return test_app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def route_mocks():
    """Patch all external dependencies used by preference routes."""
    with (
        patch(f"{ROUTE_PREFIX}.get_karaoke_instance") as mock_get_instance,
        patch(f"{ROUTE_PREFIX}.broadcast_event") as mock_broadcast,
        patch(f"{ROUTE_PREFIX}._get_active_score_phrases") as mock_phrases,
    ):
        mock_k = MagicMock()
        mock_get_instance.return_value = mock_k
        yield {
            "karaoke": mock_k,
            "broadcast": mock_broadcast,
            "phrases": mock_phrases,
        }


class TestChangePreferencesBroadcast:
    """Tests that change_preferences broadcasts Socket.IO events."""

    def test_broadcasts_preferences_update_on_success(self, client, route_mocks):
        route_mocks["karaoke"].preferences.set.return_value = (True, "Success")

        client.post("/api/change_preferences", data={"pref": "disable_bg_video", "val": "True"})

        route_mocks["broadcast"].assert_any_call(
            "preferences_update", {"key": "disable_bg_video", "value": "True"}
        )

    def test_does_not_broadcast_on_failure(self, client, route_mocks):
        route_mocks["karaoke"].preferences.set.return_value = (False, "Error")

        client.post("/api/change_preferences", data={"pref": "volume", "val": "0.5"})

        route_mocks["broadcast"].assert_not_called()

    def test_score_phrase_change_broadcasts_score_phrases_update(self, client, route_mocks):
        route_mocks["karaoke"].preferences.set.return_value = (True, "Success")
        route_mocks["phrases"].return_value = {"low": ["Bad"], "mid": ["OK"], "high": ["Great"]}

        client.post("/api/change_preferences", data={"pref": "low_score_phrases", "val": "Bad"})

        assert route_mocks["broadcast"].call_count == 2
        route_mocks["broadcast"].assert_any_call(
            "preferences_update", {"key": "low_score_phrases", "value": "Bad"}
        )
        route_mocks["broadcast"].assert_any_call(
            "score_phrases_update", {"low": ["Bad"], "mid": ["OK"], "high": ["Great"]}
        )

    def test_non_score_pref_does_not_broadcast_score_phrases(self, client, route_mocks):
        route_mocks["karaoke"].preferences.set.return_value = (True, "Success")

        client.post("/api/change_preferences", data={"pref": "hide_overlay", "val": "True"})

        assert route_mocks["broadcast"].call_count == 1
        route_mocks["broadcast"].assert_called_once_with(
            "preferences_update", {"key": "hide_overlay", "value": "True"}
        )


class TestClearPreferencesBroadcast:
    """Tests that clear_preferences broadcasts Socket.IO events."""

    def test_broadcasts_reset_and_score_phrases_on_success(self, client, route_mocks):
        route_mocks["karaoke"].preferences.reset_all.return_value = (True, "Success")
        route_mocks["phrases"].return_value = {"low": ["L"], "mid": ["M"], "high": ["H"]}

        response = client.post("/api/clear_preferences")

        assert response.get_json() == [True, "Success"]
        route_mocks["broadcast"].assert_any_call("preferences_reset", PreferenceManager.DEFAULTS)
        route_mocks["broadcast"].assert_any_call(
            "score_phrases_update", {"low": ["L"], "mid": ["M"], "high": ["H"]}
        )

    def test_does_not_broadcast_on_reset_failure(self, client, route_mocks):
        route_mocks["karaoke"].preferences.reset_all.return_value = (False, "Error")

        response = client.post("/api/clear_preferences")

        assert response.get_json() == [False, "Error"]
        route_mocks["broadcast"].assert_not_called()


class TestSmartQueueSetting:
    """Every route that can change the setting brings the queue in line with it."""

    SONGS = [("A1", "A"), ("A2", "A"), ("A3", "A"), ("A4", "A"), ("B1", "B"), ("B2", "B")]

    @pytest.fixture
    def karaoke(self, route_mocks, tmp_path):
        """A real queue and real preferences behind the routes, the setting off."""
        k = route_mocks["karaoke"]
        k.preferences = PreferenceManager(config_file_path=str(tmp_path / "config.ini"))
        k.queue_manager = QueueManager(preferences=k.preferences, events=EventSystem())
        for song, singer in self.SONGS:
            k.queue_manager.enqueue(song, singer)
        return k

    @staticmethod
    def _singers(k):
        return " ".join(item["user"] for item in k.queue_manager.queue)

    @staticmethod
    def _pinned(k):
        return [item["file"] for item in k.queue_manager.queue if item["pinned"]]

    def test_turning_it_on_rebalances_the_queue(self, client, karaoke):
        client.post("/api/change_preferences", data={"pref": "enable_fair_queue", "val": "true"})

        assert self._singers(karaoke) == "A B A B A A"

    def test_turning_it_off_keeps_the_order(self, client, karaoke):
        client.post("/api/change_preferences", data={"pref": "enable_fair_queue", "val": "true"})
        client.post("/api/change_preferences", data={"pref": "enable_fair_queue", "val": "false"})

        assert self._singers(karaoke) == "A B A B A A"

    def test_turning_it_off_clears_the_pins(self, client, karaoke):
        client.post("/api/change_preferences", data={"pref": "enable_fair_queue", "val": "true"})
        karaoke.queue_manager.move_to_bottom("B1")
        assert self._pinned(karaoke) == ["B1"]
        client.post("/api/change_preferences", data={"pref": "enable_fair_queue", "val": "false"})

        assert self._pinned(karaoke) == []
        assert self._singers(karaoke) == "A A B A A B"

    def test_changing_another_setting_leaves_a_hand_moved_song_alone(self, client, karaoke):
        client.post("/api/change_preferences", data={"pref": "enable_fair_queue", "val": "true"})
        karaoke.queue_manager.move_to_bottom("B1")
        client.post("/api/change_preferences", data={"pref": "volume", "val": "0.5"})

        assert self._pinned(karaoke) == ["B1"]
        assert self._singers(karaoke) == "A A B A A B"

    def test_a_reset_pushes_now_playing_once_and_before_the_defaults(
        self, client, karaoke, route_mocks
    ):
        """A splash judges the defaults by the autoplay that now_playing carries."""
        sent = record_events(karaoke.queue_manager._events, "queue_update", "now_playing_update")
        route_mocks["broadcast"].side_effect = lambda event, *_: sent.append((event, None))

        client.post("/api/clear_preferences")

        assert [event for event, _ in sent] == [
            "queue_update",
            "now_playing_update",
            "preferences_reset",
            "score_phrases_update",
        ]

    def test_resetting_every_preference_clears_the_pins_and_keeps_the_order(self, client, karaoke):
        client.post("/api/change_preferences", data={"pref": "enable_fair_queue", "val": "true"})
        karaoke.queue_manager.move_to_bottom("B1")
        assert self._pinned(karaoke) == ["B1"]
        client.post("/api/clear_preferences")

        assert self._pinned(karaoke) == []
        assert self._singers(karaoke) == "A A B A A B"
