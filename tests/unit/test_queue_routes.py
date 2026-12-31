import json
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask
from flask_babel import Babel

from pikaraoke.lib.auth import install_auth_gate
from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.lib.queue_manager import QueueManager
from pikaraoke.lib.singer_manager import SINGER_NAME_MAX_LENGTH
from pikaraoke.routes.queue_api import EnqueueForm, queue_api_bp
from tests.conftest import StubAdminAuth


@pytest.fixture
def app():
    """Create a Flask app for testing."""
    test_app = Flask(__name__)
    Babel(test_app)
    test_app.register_blueprint(queue_api_bp)
    return test_app


@pytest.fixture
def client(app):
    """Create a test client."""
    return app.test_client()


class TestQueueRoutes:
    """Tests for queue routes."""

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_get_current_downloads(self, mock_get_instance, client):
        """Test the get_current_downloads route."""
        mock_karaoke = MagicMock()
        mock_get_instance.return_value = mock_karaoke

        # Mock successful status return
        expected_status = {"active": {"title": "Test Song", "progress": 50}, "pending": []}
        mock_karaoke.download_manager.get_downloads_status.return_value = expected_status

        response = client.get("/api/queue/downloads")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data == expected_status

    @patch("pikaraoke.routes.queue_api.broadcast_event")
    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_add_random_says_when_the_library_ran_dry(
        self, mock_get_instance, mock_broadcast, client
    ):
        """The only outcome the queue redrawing does not already show."""
        mock_karaoke = MagicMock()
        mock_karaoke.queue_manager.queue_add_random.return_value = False
        mock_get_instance.return_value = mock_karaoke

        response = client.post("/api/queue/addrandom/3")

        assert response.status_code == 200
        assert response.get_json() == {"success": False, "message": "Ran out of songs!"}

    @patch("pikaraoke.routes.queue_api.broadcast_event")
    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_add_random_stays_quiet_when_it_worked(self, mock_get_instance, mock_broadcast, client):
        mock_karaoke = MagicMock()
        mock_karaoke.queue_manager.queue_add_random.return_value = True
        mock_get_instance.return_value = mock_karaoke

        response = client.post("/api/queue/addrandom/3")

        assert response.get_json() == {"success": True, "message": ""}

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_delete_download_error(self, mock_get_instance, client):
        """Test the delete_download_error route."""
        mock_karaoke = MagicMock()
        mock_get_instance.return_value = mock_karaoke

        # Test successful deletion
        mock_karaoke.download_manager.remove_error.return_value = True
        response = client.delete("/api/queue/downloads/errors/123")
        assert response.status_code == 200
        assert json.loads(response.data)["success"] is True

        # Test not found
        mock_karaoke.download_manager.remove_error.return_value = False
        response = client.delete("/api/queue/downloads/errors/999")
        assert response.status_code == 404
        assert json.loads(response.data)["success"] is False


class TestEnqueueRequiresName:
    """A queue add must carry a name. A blank performer writes a leaderboard row
    no UI can correct, and nothing legitimate sends one."""

    @pytest.mark.parametrize("name", ["", "   ", "\t"])
    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_blank_name_refused(self, mock_get_instance, client, name):
        response = client.post(
            "/api/enqueue", data={"song_to_add": "Song.mp4", "song_added_by": name}
        )

        assert response.status_code == 422
        # Validation refuses before the view runs, so nothing is queued.
        mock_get_instance.assert_not_called()

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_absent_name_refused(self, mock_get_instance, client):
        response = client.post("/api/enqueue", data={"song_to_add": "Song.mp4"})

        assert response.status_code == 422
        mock_get_instance.assert_not_called()

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_a_name_over_the_cap_is_refused(self, mock_get_instance, client):
        response = client.post(
            "/api/enqueue",
            data={"song_to_add": "Song.mp4", "song_added_by": "x" * (SINGER_NAME_MAX_LENGTH + 1)},
        )

        assert response.status_code == 422
        mock_get_instance.assert_not_called()

    @pytest.mark.parametrize(
        "bad_name",
        [
            '<img src=x onerror="console.log(document.domain)">',
            "Alice <script>",
            "Bob > Carol",
        ],
    )
    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_angle_brackets_in_name_refused(self, mock_get_instance, client, bad_name):
        response = client.post(
            "/api/enqueue", data={"song_to_add": "Song.mp4", "song_added_by": bad_name}
        )

        assert response.status_code == 422
        mock_get_instance.assert_not_called()

    def test_the_name_is_normalised_on_load(self):
        data = EnqueueForm().load({"song_to_add": "Song.mp4", "song_added_by": "  Jo   B  "})
        assert data["song_added_by"] == "Jo B"

    @patch("pikaraoke.routes.queue_api.broadcast_event")
    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_a_merged_name_is_turned_away(self, mock_get_instance, mock_broadcast, client):
        mock_karaoke = MagicMock()
        mock_karaoke.song_manager.songs = {"Song.mp4"}
        mock_karaoke.singer_manager.merged_into_name.return_value = "Dave"
        mock_get_instance.return_value = mock_karaoke

        response = client.post(
            "/api/enqueue", data={"song_to_add": "Song.mp4", "song_added_by": "Dvae"}
        )

        assert response.status_code == 200
        ok, message = response.get_json()["success"]
        assert ok is False
        assert "Dave" in message
        # The guard returns before the enqueue path broadcasts, so nothing queued.
        mock_broadcast.assert_not_called()


class TestEnqueueRequiresSongInLibrary:
    """POST /api/enqueue must only accept songs that exist in k.song_manager.songs."""

    @pytest.mark.parametrize(
        "bad_song",
        [
            "/home/pi/Videos/private.mp4",
            "/etc/passwd",
            "http://192.168.1.1/stream.mp4",
            "-loglevel",
        ],
    )
    @patch("pikaraoke.routes.queue_api.broadcast_event")
    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_song_outside_library_rejected_with_400(
        self, mock_get_instance, mock_broadcast, client, bad_song, queue_env
    ):
        qm, mock_karaoke, _queue_updates, _now_playing_updates = queue_env
        mock_karaoke.song_manager.songs = {"/songs/legitimate---dQw4w9WgXcQ.mp4"}
        mock_get_instance.return_value = mock_karaoke

        response = client.post(
            "/api/enqueue", data={"song_to_add": bad_song, "song_added_by": "guest"}
        )

        assert response.status_code == 400
        data = response.get_json()
        assert data["success"][0] is False
        assert qm.queue == []
        mock_broadcast.assert_not_called()

    @patch("pikaraoke.routes.queue_api.broadcast_event")
    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_song_in_library_accepted(self, mock_get_instance, mock_broadcast, client, queue_env):
        song_path = "/songs/Artist - Song---dQw4w9WgXcQ.mp4"
        qm, mock_karaoke, _queue_updates, _now_playing_updates = queue_env
        mock_karaoke.song_manager.songs = {song_path}
        mock_karaoke.song_manager.display_name_from_path.return_value = "Artist - Song"
        mock_karaoke.singer_manager.merged_into_name.return_value = None
        mock_get_instance.return_value = mock_karaoke

        response = client.post(
            "/api/enqueue", data={"song_to_add": song_path, "song_added_by": "guest"}
        )

        assert response.status_code == 200
        assert response.get_json()["song"] == "Artist - Song"
        assert response.get_json()["success"][0] is True
        assert qm.queue[0]["file"] == song_path
        assert qm.queue[0]["user"] == "guest"
        assert qm.queue[0]["semitones"] == 0
        mock_broadcast.assert_called_once_with("queue_update")

    @patch("pikaraoke.routes.queue_api.broadcast_event")
    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_a_saved_key_is_pre_applied(self, mock_get_instance, mock_broadcast, client, queue_env):
        song_path = "/songs/Artist - Song---dQw4w9WgXcQ.mp4"
        qm, mock_karaoke, _queue_updates, _now_playing_updates = queue_env
        mock_karaoke.song_manager.songs = {song_path}
        mock_karaoke.singer_manager.merged_into_name.return_value = None
        mock_karaoke.singer_manager.get_saved_key.return_value = -2
        mock_get_instance.return_value = mock_karaoke

        response = client.post(
            "/api/enqueue", data={"song_to_add": song_path, "song_added_by": "Alice"}
        )

        assert response.status_code == 200
        assert qm.queue[0]["semitones"] == -2
        mock_karaoke.singer_manager.get_saved_key.assert_called_once_with("Alice", song_path)


class TestEnqueueNameLock:
    """Enqueue consults the lock barrier, telling the client to claim or log in."""

    def _in_library(self, mock_karaoke, song_path):
        mock_karaoke.song_manager.songs = {song_path}
        mock_karaoke.song_manager.display_name_from_path.return_value = "Artist - Song"
        mock_karaoke.singer_manager.merged_into_name.return_value = None

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_a_protected_name_not_logged_in_is_refused(
        self, mock_get_instance, app, client, queue_env
    ):
        from tests.conftest import StubAdminAuth

        app.config["ADMIN_AUTH"] = StubAdminAuth(admin=False)
        song_path = "/songs/a---dQw4w9WgXcQ.mp4"
        _qm, mock_karaoke, _qu, _np = queue_env
        self._in_library(mock_karaoke, song_path)
        mock_karaoke.singer_manager.is_protected.return_value = True
        mock_karaoke.singer_manager.session_token.return_value = "tok"
        mock_get_instance.return_value = mock_karaoke

        resp = client.post("/api/enqueue", data={"song_to_add": song_path, "song_added_by": "Dave"})
        body = resp.get_json()
        assert body["success"][0] is False
        assert body["auth_required"] is True

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_enforcement_refuses_an_unprotected_name(
        self, mock_get_instance, app, client, queue_env
    ):
        from tests.conftest import StubAdminAuth

        app.config["ADMIN_AUTH"] = StubAdminAuth(admin=False)
        song_path = "/songs/a---dQw4w9WgXcQ.mp4"
        _qm, mock_karaoke, _qu, _np = queue_env
        self._in_library(mock_karaoke, song_path)
        mock_karaoke.require_singer_password = True
        mock_get_instance.return_value = mock_karaoke

        resp = client.post(
            "/api/enqueue", data={"song_to_add": song_path, "song_added_by": "Newbie"}
        )
        assert resp.get_json()["auth_required"] is True

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_enforcement_applies_to_the_admin_too(self, mock_get_instance, app, client, queue_env):
        # Being the host is no exemption: the admin follows the singer-name rules
        # like everyone else, so enforcement still asks them to set a password.
        from tests.conftest import StubAdminAuth

        app.config["ADMIN_AUTH"] = StubAdminAuth(admin=True)
        song_path = "/songs/a---dQw4w9WgXcQ.mp4"
        _qm, mock_karaoke, _qu, _np = queue_env
        self._in_library(mock_karaoke, song_path)
        mock_karaoke.require_singer_password = True
        mock_get_instance.return_value = mock_karaoke

        resp = client.post("/api/enqueue", data={"song_to_add": song_path, "song_added_by": "Host"})
        assert resp.get_json()["auth_required"] is True


class TestQueueApiContract:
    """Tests that verify the queue API returns expected data structure.

    These tests prevent regressions where API changes break the frontend.
    The queue and home pages depend on these endpoints returning specific fields.
    """

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_get_queue_returns_required_fields(self, mock_get_instance, client, queue_env):
        """GET /get_queue must return all fields the frontend expects."""
        qm, mock_karaoke, _queue_updates, _now_playing_updates = queue_env
        qm.enqueue("/songs/Artist - Song---abc123.mp4", "TestUser")
        mock_get_instance.return_value = mock_karaoke

        response = client.get("/api/get_queue")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert isinstance(data, list)
        assert len(data) == 1
        # Verify all required fields are present
        item = data[0]
        assert "user" in item
        assert "file" in item
        assert "title" in item
        assert "semitones" in item
        assert item["pinned"] is False

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_get_queue_empty_returns_empty_array(self, mock_get_instance, client):
        """GET /get_queue must return empty array when queue is empty."""
        mock_karaoke = MagicMock()
        mock_karaoke.queue_manager.queue = []
        mock_get_instance.return_value = mock_karaoke

        response = client.get("/api/get_queue")

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data == []


def _make_queue_item(n: int) -> dict:
    """Create a queue item dict for testing."""
    return {
        "file": f"/songs/song{n}.mp4",
        "title": f"Song {n}",
        "user": f"User{n}",
        "semitones": 0,
        "pinned": False,
    }


@pytest.fixture
def queue_env(tmp_path):
    """Create a QueueManager with event tracking and mock karaoke instance.

    Returns (queue_manager, mock_karaoke, queue_updates, now_playing_updates).
    """
    events = EventSystem()
    preferences = PreferenceManager(config_file_path=str(tmp_path / "config.ini"))
    qm = QueueManager(
        preferences=preferences,
        events=events,
        get_now_playing_user=lambda: None,
        filename_from_path=lambda path, *args: path.split("/")[-1],
        get_available_songs=lambda: [],
    )

    queue_updates = []
    now_playing_updates = []
    events.on("queue_update", lambda: queue_updates.append(True))
    events.on("now_playing_update", lambda: now_playing_updates.append(True))

    mock_karaoke = MagicMock()
    mock_karaoke.preferences = preferences
    mock_karaoke.queue_manager = qm
    mock_karaoke.song_manager.display_name_from_path.return_value = "song"
    mock_karaoke.singer_manager.get_saved_key.return_value = 0
    # The ordinary path: an unprotected name, no password policy, so the lock
    # barrier lets the add through without consulting is_admin().
    mock_karaoke.singer_manager.is_protected.return_value = False
    mock_karaoke.require_singer_password = False

    return qm, mock_karaoke, queue_updates, now_playing_updates


class TestUnpinRoute:
    """The host hands a song back to the smart queue; the room only sees the pin."""

    @pytest.fixture
    def smart_queue(self, queue_env):
        """A2 pinned second, where the smart queue would put B1."""
        qm, mock_karaoke, _queue_updates, _now_playing_updates = queue_env
        mock_karaoke.preferences.set("enable_fair_queue", True)
        for song, singer in [("A1", "A"), ("B1", "B"), ("A2", "A"), ("B2", "B")]:
            qm.enqueue(song, singer)
        qm.queue_edit("A2", "up")
        with patch("pikaraoke.routes.queue_api.get_karaoke_instance", return_value=mock_karaoke):
            yield qm

    @staticmethod
    def _client(admin: bool):
        app = Flask(__name__)
        app.secret_key = "test"
        app.config["ADMIN_AUTH"] = StubAdminAuth(admin)
        Babel(app)
        app.register_blueprint(queue_api_bp)
        install_auth_gate(app)
        return app.test_client()

    @staticmethod
    def _pins(client) -> list[tuple[str, bool]]:
        return [(item["file"], item["pinned"]) for item in client.get("/api/get_queue").get_json()]

    def test_the_host_unpins_a_song_and_the_queue_rebalances(self, smart_queue):
        host = self._client(admin=True)

        response = host.post("/api/queue/edit?action=unpin&song=A2")

        assert response.get_json() == {"success": True}
        assert self._pins(host) == [("A1", False), ("B1", False), ("A2", False), ("B2", False)]

    def test_a_guest_sees_the_pin_but_cannot_clear_it(self, smart_queue):
        guest = self._client(admin=False)

        response = guest.post("/api/queue/edit?action=unpin&song=A2")

        assert response.status_code == 403
        assert self._pins(guest) == [("A1", False), ("A2", True), ("B1", False), ("B2", False)]


class TestQueueEditSocketUpdates:
    """Tests that queue edit actions call appropriate QueueManager methods.

    These tests prevent regressions where queue changes don't trigger updates.
    QueueManager methods emit events (queue_update, now_playing_update) which
    update the splash screen's "up next" display. See commit 7b3909a for context.
    """

    @pytest.fixture
    def app_with_secret(self):
        """Create a Flask app with secret key for session support.

        Admin by default: these exercise the queue edits and the pitch action
        itself, not the owner gate pitch now runs (see TestQueuePitchOwnerGate).
        """
        app = Flask(__name__)
        app.secret_key = "test"
        app.config["ADMIN_AUTH"] = StubAdminAuth(admin=True)
        app.register_blueprint(queue_api_bp)
        app.extensions["babel"] = MagicMock()
        return app

    @pytest.fixture
    def client_with_session(self, app_with_secret):
        """Create a test client with session support."""
        return app_with_secret.test_client()

    @pytest.mark.parametrize(
        "action,song_param",
        [
            ("delete", "&song=/songs/song1.mp4"),
            ("up", "&song=/songs/song2.mp4"),
            ("down", "&song=/songs/song1.mp4"),
            ("clear", ""),
        ],
    )
    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    @patch("pikaraoke.routes.queue_api.broadcast_event")
    def test_queue_edit_emits_events(
        self,
        mock_broadcast,
        mock_get_instance,
        client_with_session,
        action,
        song_param,
        queue_env,
    ):
        """Queue edit actions emit queue_update and now_playing_update events."""
        qm, mock_karaoke, queue_updates, now_playing_updates = queue_env
        qm.queue = [_make_queue_item(1), _make_queue_item(2)]
        mock_get_instance.return_value = mock_karaoke

        response = client_with_session.post(f"/api/queue/edit?action={action}{song_param}")

        assert response.status_code == 200
        assert response.get_json()["success"] is True
        assert len(queue_updates) >= 1, "queue_update event should be emitted"
        assert len(now_playing_updates) >= 1, "now_playing_update event should be emitted"

    @pytest.mark.parametrize(
        "action,song_param,expected_new_index",
        [
            ("top", "&song=/songs/song2.mp4", 0),
            ("bottom", "&song=/songs/song1.mp4", 2),
        ],
    )
    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_queue_edit_top_bottom_emits_events(
        self,
        mock_get_instance,
        client_with_session,
        action,
        song_param,
        expected_new_index,
        queue_env,
    ):
        """Top/Bottom actions use QueueManager.reorder() which emits events."""
        qm, mock_karaoke, queue_updates, now_playing_updates = queue_env
        qm.queue = [_make_queue_item(1), _make_queue_item(2), _make_queue_item(3)]
        mock_get_instance.return_value = mock_karaoke

        response = client_with_session.post(f"/api/queue/edit?action={action}{song_param}")

        assert response.status_code == 200
        assert response.get_json()["success"] is True
        assert qm.queue[expected_new_index]["file"] in song_param.split("=")[1]
        assert len(queue_updates) == 1, "queue_update event should be emitted once"
        assert len(now_playing_updates) == 1, "now_playing_update event should be emitted once"

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_queue_reorder_drag_drop_emits_events(
        self, mock_get_instance, client_with_session, queue_env
    ):
        """Drag-and-drop reorder uses QueueManager.reorder() which emits events."""
        qm, mock_karaoke, queue_updates, now_playing_updates = queue_env
        qm.queue = [_make_queue_item(n) for n in range(1, 5)]
        mock_get_instance.return_value = mock_karaoke

        response = client_with_session.post(
            "/api/queue/reorder", data={"old_index": "1", "new_index": "3"}
        )

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["success"] is True
        assert qm.queue[3]["file"] == "/songs/song2.mp4"
        assert len(queue_updates) == 1, "queue_update event should be emitted once"
        assert len(now_playing_updates) == 1, "now_playing_update event should be emitted once"

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_a_drag_moves_the_song_it_names_after_the_queue_changed(
        self, mock_get_instance, client_with_session, queue_env
    ):
        """A song added since the page rendered leaves the old index naming another."""
        qm, mock_karaoke, _queue_updates, _now_playing_updates = queue_env
        mock_karaoke.preferences.set("enable_fair_queue", True)
        # A percent sign in the name, which a second decode would mangle.
        dragged = "/songs/100%25 Señorita & más---abcdefghijk.mp4"
        qm.queue = [_make_queue_item(n) for n in range(1, 5)]
        qm.queue.insert(3, _make_queue_item(5) | {"file": dragged})
        mock_get_instance.return_value = mock_karaoke

        response = client_with_session.post(
            "/api/queue/reorder", data={"old_index": "2", "new_index": "1", "song": dragged}
        )

        assert response.get_json() == {"success": True}
        assert [item["file"] for item in qm.queue] == [
            "/songs/song1.mp4",
            dragged,
            "/songs/song2.mp4",
            "/songs/song3.mp4",
            "/songs/song4.mp4",
        ]
        assert [item["file"] for item in qm.queue if item["pinned"]] == [dragged]

    @pytest.mark.parametrize("song", ["/songs/played.mp4", ""])
    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_dragging_a_song_no_longer_queued_moves_nothing(
        self, mock_get_instance, client_with_session, queue_env, song
    ):
        qm, mock_karaoke, queue_updates, _now_playing_updates = queue_env
        mock_karaoke.preferences.set("enable_fair_queue", True)
        qm.queue = [_make_queue_item(n) for n in range(1, 4)]
        mock_get_instance.return_value = mock_karaoke

        response = client_with_session.post(
            "/api/queue/reorder", data={"old_index": "2", "new_index": "0", "song": song}
        )

        assert response.get_json() == {"success": False}
        assert qm.queue == [_make_queue_item(n) for n in range(1, 4)]
        assert queue_updates == []

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_queue_pitch_sets_song_key(self, mock_get_instance, client_with_session, queue_env):
        """Pre-setting a queued song's key updates it and emits now_playing_update."""
        qm, mock_karaoke, _queue_updates, now_playing_updates = queue_env
        qm.queue = [_make_queue_item(1), _make_queue_item(2)]
        mock_get_instance.return_value = mock_karaoke

        response = client_with_session.post("/api/queue/pitch?song=/songs/song1.mp4&semitones=4")

        assert response.status_code == 200
        assert response.get_json()["success"] is True
        assert qm.queue[0]["semitones"] == 4
        assert len(now_playing_updates) == 1, "now_playing_update event should be emitted once"

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_queue_pitch_saves_the_key_for_the_singer(
        self, mock_get_instance, client_with_session, queue_env
    ):
        """The key is remembered against whoever queued the song, not the slot."""
        qm, mock_karaoke, _queue_updates, _now_playing_updates = queue_env
        qm.queue = [_make_queue_item(1)]
        mock_get_instance.return_value = mock_karaoke

        client_with_session.post("/api/queue/pitch?song=/songs/song1.mp4&semitones=4")

        mock_karaoke.singer_manager.save_key.assert_called_once_with("User1", "/songs/song1.mp4", 4)

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_queue_pitch_on_an_unqueued_song_saves_nothing(
        self, mock_get_instance, client_with_session, queue_env
    ):
        qm, mock_karaoke, _queue_updates, _now_playing_updates = queue_env
        mock_get_instance.return_value = mock_karaoke

        response = client_with_session.post("/api/queue/pitch?song=/songs/gone.mp4&semitones=4")

        assert response.get_json()["success"] is False
        mock_karaoke.singer_manager.save_key.assert_not_called()


class TestQueuePitchOwnerGate:
    """Setting a queued song's key widened to the song's own singer.

    The key is already saved against the queue item's user, so the owner lands it
    on their own name; a stranger is refused before anything is written.
    """

    def _client(self, admin: bool, cookie: str | None):
        app = Flask(__name__)
        app.secret_key = "test"
        app.config["ADMIN_AUTH"] = StubAdminAuth(admin)
        Babel(app)
        app.register_blueprint(queue_api_bp)
        app.add_url_rule("/", "home.home", lambda: "")
        client = app.test_client()
        if cookie is not None:
            client.set_cookie("user", cookie)
        return client

    def _karaoke(self):
        k = MagicMock()
        k.queue_manager.get_song_user.return_value = "Bob"
        k.queue_manager.set_song_semitones.return_value = True
        return k

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_the_songs_singer_sets_its_key(self, get_instance):
        get_instance.return_value = k = self._karaoke()
        response = self._client(admin=False, cookie="Bob").post(
            "/api/queue/pitch?song=/songs/song1.mp4&semitones=4"
        )
        assert response.status_code == 200
        k.singer_manager.save_key.assert_called_once_with("Bob", "/songs/song1.mp4", 4)

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_another_guest_is_refused_and_writes_nothing(self, get_instance):
        get_instance.return_value = k = self._karaoke()
        response = self._client(admin=False, cookie="Someone Else").post(
            "/api/queue/pitch?song=/songs/song1.mp4&semitones=4"
        )
        assert response.status_code == 403
        k.singer_manager.save_key.assert_not_called()

    @patch("pikaraoke.routes.queue_api.get_karaoke_instance")
    def test_the_admin_sets_any_songs_key(self, get_instance):
        get_instance.return_value = k = self._karaoke()
        response = self._client(admin=True, cookie=None).post(
            "/api/queue/pitch?song=/songs/song1.mp4&semitones=4"
        )
        assert response.status_code == 200
        k.singer_manager.save_key.assert_called_once_with("Bob", "/songs/song1.mp4", 4)
