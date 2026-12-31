"""Unit tests for Karaoke queue operations."""

from unittest.mock import MagicMock, patch

import pytest

from pikaraoke.karaoke import SongInUseError
from pikaraoke.lib.play_history_manager import PlayHistoryManager
from pikaraoke.lib.playback_controller import PlaybackController, PlaybackResult
from pikaraoke.lib.singer_manager import SingerManager
from tests.conftest import QUEUE_ANNOUNCEMENTS, record_events


def _singers(karaoke) -> str:
    """The queue's singers in running order."""
    return " ".join(item["user"] for item in karaoke.queue_manager.queue)


class TestEnqueue:
    """Tests for the enqueue method."""

    def test_enqueue_adds_song_to_queue(self, mock_karaoke):
        """Test that enqueue adds a song to the queue."""
        result = mock_karaoke.queue_manager.enqueue("/songs/test---dQw4w9WgXcQ.mp4", "TestUser")

        assert len(mock_karaoke.queue_manager.queue) == 1
        assert mock_karaoke.queue_manager.queue[0]["file"] == "/songs/test---dQw4w9WgXcQ.mp4"
        assert mock_karaoke.queue_manager.queue[0]["user"] == "TestUser"
        assert mock_karaoke.queue_manager.queue[0]["title"] == "test"
        assert mock_karaoke.queue_manager.queue[0]["semitones"] == 0
        assert result[0] is True

    def test_enqueue_with_semitones(self, mock_karaoke):
        """Test that enqueue respects semitones parameter."""
        mock_karaoke.queue_manager.enqueue("/songs/test---abc123.mp4", "TestUser", semitones=3)

        assert mock_karaoke.queue_manager.queue[0]["semitones"] == 3

    def test_enqueue_duplicate_song_rejected(self, mock_karaoke):
        """Test that the same song cannot be added twice."""
        mock_karaoke.queue_manager.enqueue("/songs/test---abc123.mp4", "User1")
        result = mock_karaoke.queue_manager.enqueue("/songs/test---abc123.mp4", "User2")

        assert isinstance(result, list)
        assert result[0] is False
        assert isinstance(result[1], str)
        assert len(mock_karaoke.queue_manager.queue) == 1

    def test_enqueue_add_to_front(self, mock_karaoke):
        """Test that add_to_front puts song at position 0."""
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        mock_karaoke.queue_manager.enqueue("/songs/song2---def.mp4", "User2")
        mock_karaoke.queue_manager.enqueue("/songs/song3---ghi.mp4", "User3", add_to_front=True)

        assert mock_karaoke.queue_manager.queue[0]["file"] == "/songs/song3---ghi.mp4"
        assert len(mock_karaoke.queue_manager.queue) == 3

    def test_enqueue_user_limit_enforced(self, mock_karaoke):
        """Test that user song limit is enforced."""
        mock_karaoke.preferences.set("limit_user_songs_by", 2)

        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "LimitedUser")
        mock_karaoke.queue_manager.enqueue("/songs/song2---def.mp4", "LimitedUser")
        result = mock_karaoke.queue_manager.enqueue("/songs/song3---ghi.mp4", "LimitedUser")

        assert result[0] is False
        assert len(mock_karaoke.queue_manager.queue) == 2

    def test_enqueue_user_limit_not_applied_to_pikaraoke(self, mock_karaoke):
        """Test that Pikaraoke user bypasses song limit."""
        mock_karaoke.preferences.set("limit_user_songs_by", 1)

        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "Pikaraoke")
        result = mock_karaoke.queue_manager.enqueue("/songs/song2---def.mp4", "Pikaraoke")

        assert result[0] is True
        assert len(mock_karaoke.queue_manager.queue) == 2

    def test_enqueue_user_limit_not_applied_to_randomizer(self, mock_karaoke):
        """Test that Randomizer user bypasses song limit."""
        mock_karaoke.preferences.set("limit_user_songs_by", 1)

        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "Randomizer")
        result = mock_karaoke.queue_manager.enqueue("/songs/song2---def.mp4", "Randomizer")

        assert result[0] is True
        assert len(mock_karaoke.queue_manager.queue) == 2


class TestQueueEdit:
    """Tests for the queue_edit method."""

    def test_queue_edit_move_up(self, mock_karaoke):
        """Test moving a song up in the queue."""
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        mock_karaoke.queue_manager.enqueue("/songs/song2---def.mp4", "User2")
        mock_karaoke.queue_manager.enqueue("/songs/song3---ghi.mp4", "User3")

        result = mock_karaoke.queue_manager.queue_edit("/songs/song3---ghi.mp4", "up")

        assert result is True
        assert mock_karaoke.queue_manager.queue[1]["file"] == "/songs/song3---ghi.mp4"

    def test_queue_edit_move_down(self, mock_karaoke):
        """Test moving a song down in the queue."""
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        mock_karaoke.queue_manager.enqueue("/songs/song2---def.mp4", "User2")
        mock_karaoke.queue_manager.enqueue("/songs/song3---ghi.mp4", "User3")

        result = mock_karaoke.queue_manager.queue_edit("/songs/song1---abc.mp4", "down")

        assert result is True
        assert mock_karaoke.queue_manager.queue[1]["file"] == "/songs/song1---abc.mp4"

    def test_queue_edit_delete(self, mock_karaoke):
        """Test deleting a song from the queue."""
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        mock_karaoke.queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        result = mock_karaoke.queue_manager.queue_edit("/songs/song1---abc.mp4", "delete")

        assert result is True
        assert len(mock_karaoke.queue_manager.queue) == 1
        assert mock_karaoke.queue_manager.queue[0]["file"] == "/songs/song2---def.mp4"

    def test_queue_edit_move_up_first_song_fails(self, mock_karaoke):
        """Test that moving the first song up fails gracefully."""
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        mock_karaoke.queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        result = mock_karaoke.queue_manager.queue_edit("/songs/song1---abc.mp4", "up")

        assert result is False
        assert mock_karaoke.queue_manager.queue[0]["file"] == "/songs/song1---abc.mp4"

    def test_queue_edit_move_down_last_song_fails(self, mock_karaoke):
        """Test that moving the last song down fails gracefully."""
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        mock_karaoke.queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        result = mock_karaoke.queue_manager.queue_edit("/songs/song2---def.mp4", "down")

        assert result is False
        assert mock_karaoke.queue_manager.queue[1]["file"] == "/songs/song2---def.mp4"

    def test_queue_edit_nonexistent_song_fails(self, mock_karaoke):
        """Test that editing a non-existent song fails."""
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        result = mock_karaoke.queue_manager.queue_edit("nonexistent.mp4", "delete")

        assert result is False
        assert len(mock_karaoke.queue_manager.queue) == 1

    def test_queue_edit_invalid_action_fails(self, mock_karaoke):
        """Test that an invalid action fails."""
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        result = mock_karaoke.queue_manager.queue_edit("song1---abc.mp4", "invalid")

        assert result is False


class TestQueueAddRandom:
    """Tests for the queue_add_random method."""

    def test_queue_add_random_adds_songs(self, mock_karaoke_with_songs):
        """Test that random songs are added to the queue."""
        result = mock_karaoke_with_songs.queue_manager.queue_add_random(3)

        assert result is True
        assert len(mock_karaoke_with_songs.queue_manager.queue) == 3

    def test_queue_add_random_no_duplicates(self, mock_karaoke_with_songs):
        """Test that random doesn't add songs already in queue."""
        mock_karaoke_with_songs.queue_manager.enqueue(
            "/songs/Artist - Song One---abc123.mp4", "User1"
        )

        mock_karaoke_with_songs.queue_manager.queue_add_random(4)

        files = [item["file"] for item in mock_karaoke_with_songs.queue_manager.queue]
        assert len(files) == len(set(files))  # No duplicates

    def test_queue_add_random_empty_library_fails(self, mock_karaoke):
        """Test that adding random from empty library fails."""
        result = mock_karaoke.queue_manager.queue_add_random(3)

        assert result is False
        assert len(mock_karaoke.queue_manager.queue) == 0

    def test_queue_add_random_partial_when_not_enough_songs(self, mock_karaoke_with_songs):
        """Test that it adds what it can when requesting more than available."""
        result = mock_karaoke_with_songs.queue_manager.queue_add_random(10)

        assert result is False  # Returns False when ran out
        assert len(mock_karaoke_with_songs.queue_manager.queue) == 5  # Added all available


class TestQueueClear:
    """Tests for the queue_clear method."""

    def test_queue_clear_empties_queue(self, mock_karaoke):
        """Test that queue_clear removes all songs."""
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        mock_karaoke.queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        mock_karaoke.queue_manager.queue_clear()

        assert len(mock_karaoke.queue_manager.queue) == 0


class TestRenameSong:
    """A queued song can be renamed and still plays when its turn arrives."""

    SONG = "/songs/Old Name---dQw4w9WgXcQ.mp4"
    NEW_STEM = "New Name---dQw4w9WgXcQ"

    def test_the_queue_entry_follows_the_file(self, mock_karaoke):
        mock_karaoke.queue_manager.enqueue(self.SONG, "Singer", semitones=3)

        new_path = mock_karaoke.rename_song(self.SONG, self.NEW_STEM)

        entry = mock_karaoke.queue_manager.queue[0]
        assert entry["file"] == new_path
        assert entry["title"] == "New Name"
        assert entry["user"] == "Singer"
        assert entry["semitones"] == 3

    def test_the_position_is_kept(self, mock_karaoke):
        mock_karaoke.queue_manager.enqueue("/songs/First---aaaaaaaaaaa.mp4", "A")
        mock_karaoke.queue_manager.enqueue(self.SONG, "B")
        mock_karaoke.queue_manager.enqueue("/songs/Third---ccccccccccc.mp4", "C")

        mock_karaoke.rename_song(self.SONG, self.NEW_STEM)

        assert [item["title"] for item in mock_karaoke.queue_manager.queue] == [
            "First",
            "New Name",
            "Third",
        ]

    def test_renaming_a_queued_song_announces_the_new_title(self, mock_karaoke):
        mock_karaoke.queue_manager.enqueue(self.SONG, "Singer")
        emitted = []
        mock_karaoke.events.on("queue_update", lambda: emitted.append(True))

        mock_karaoke.rename_song(self.SONG, self.NEW_STEM)

        assert emitted

    def test_a_song_that_is_not_queued_renames_anyway(self, mock_karaoke):
        new_path = mock_karaoke.rename_song(self.SONG, self.NEW_STEM)

        assert new_path == "/songs/New Name---dQw4w9WgXcQ.mp4"
        assert mock_karaoke.queue_manager.queue == []

    def test_the_claimed_song_is_refused(self, mock_karaoke):
        mock_karaoke.song_manager.songs.add(self.SONG)
        mock_karaoke.queue_manager.enqueue(self.SONG, "Singer")
        mock_karaoke.playback_controller.now_playing_filename = self.SONG

        with pytest.raises(SongInUseError):
            mock_karaoke.rename_song(self.SONG, self.NEW_STEM)

        assert mock_karaoke.queue_manager.queue[0]["file"] == self.SONG
        assert self.SONG in mock_karaoke.song_manager.songs


class TestIsSongInQueue:
    """Tests for the is_song_in_queue method."""

    def test_is_song_in_queue_true(self, mock_karaoke):
        """Test detection of song in queue."""
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        assert mock_karaoke.queue_manager.is_song_in_queue("/songs/song1---abc.mp4") is True

    def test_is_song_in_queue_false(self, mock_karaoke):
        """Test detection of song not in queue."""
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        assert mock_karaoke.queue_manager.is_song_in_queue("/songs/other---xyz.mp4") is False

    def test_is_song_in_queue_empty(self, mock_karaoke):
        """Test with empty queue."""
        assert mock_karaoke.queue_manager.is_song_in_queue("/songs/song1---abc.mp4") is False


class TestIsUserLimited:
    """Tests for the is_user_limited method."""

    def test_is_user_limited_disabled(self, mock_karaoke):
        """Test that limit of 0 means no limit."""
        mock_karaoke.preferences.set("limit_user_songs_by", 0)
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        mock_karaoke.queue_manager.enqueue("/songs/song2---def.mp4", "User1")

        assert mock_karaoke.queue_manager.is_user_limited("User1") is False

    def test_is_user_limited_under_limit(self, mock_karaoke):
        """Test user under the limit."""
        mock_karaoke.preferences.set("limit_user_songs_by", 3)
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        assert mock_karaoke.queue_manager.is_user_limited("User1") is False

    def test_is_user_limited_at_limit(self, mock_karaoke):
        """Test user at the limit."""
        mock_karaoke.preferences.set("limit_user_songs_by", 2)
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        mock_karaoke.queue_manager.enqueue("/songs/song2---def.mp4", "User1")

        assert mock_karaoke.queue_manager.is_user_limited("User1") is True

    def test_is_user_limited_counts_now_playing(self, mock_karaoke):
        """Test that currently playing song counts toward limit."""
        mock_karaoke.preferences.set("limit_user_songs_by", 2)
        mock_karaoke.playback_controller.now_playing_user = "User1"
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        assert mock_karaoke.queue_manager.is_user_limited("User1") is True

    def test_is_user_limited_matches_names_case_insensitively(self, mock_karaoke):
        """One singer typing a different capitalisation is still the same singer."""
        mock_karaoke.preferences.set("limit_user_songs_by", 2)
        mock_karaoke.playback_controller.now_playing_user = "USER1"
        mock_karaoke.queue_manager.enqueue("/songs/song1---abc.mp4", "user1")

        assert mock_karaoke.queue_manager.is_user_limited("User1") is True


class TestRenameSinger:
    """The orchestrator moving a singer across the queue, screen, history and row."""

    def _row(self, singer_id, name):
        return {"id": singer_id, "name": name, "created_at": "now"}

    def test_a_free_name_moves_everything(self, mock_karaoke):
        mock_karaoke.singer_manager.find.side_effect = lambda n: (
            self._row(1, "Dvae") if n.lower() == "dvae" else None
        )
        mock_karaoke.queue_manager.enqueue("/songs/s1---abc.mp4", "Dvae")
        mock_karaoke.playback_controller.now_playing_user = "Dvae"
        mock_karaoke.play_history._current_performer = "Dvae"

        assert mock_karaoke.rename_singer("Dvae", "Davey") == "renamed"
        assert mock_karaoke.queue_manager.queue[0]["user"] == "Davey"
        assert mock_karaoke.playback_controller.now_playing_user == "Davey"
        assert mock_karaoke.play_history._current_performer == "Davey"
        mock_karaoke.singer_manager.rename.assert_called_once_with("Dvae", "Davey")

    def test_nothing_owned_is_adoption(self, mock_karaoke):
        assert mock_karaoke.rename_singer("Dvae", "Davey") == "adopt"
        mock_karaoke.singer_manager.rename.assert_not_called()

    def test_a_taken_name_with_data_is_refused(self, mock_karaoke):
        mock_karaoke.singer_manager.find.side_effect = lambda n: (
            self._row(1, "Dvae") if n.lower() == "dvae" else self._row(2, "Dave")
        )
        mock_karaoke.queue_manager.enqueue("/songs/s1---abc.mp4", "Dvae")
        assert mock_karaoke.rename_singer("Dvae", "Dave") == "taken"
        # Refused before anything moves.
        assert mock_karaoke.queue_manager.queue[0]["user"] == "Dvae"
        mock_karaoke.singer_manager.rename.assert_not_called()

    def test_an_empty_name_onto_an_existing_one_just_adopts(self, mock_karaoke):
        # old owns nothing, new exists: taking the existing identity, not a merge.
        mock_karaoke.singer_manager.find.side_effect = lambda n: (
            self._row(2, "Dave") if n.lower() == "dave" else None
        )
        assert mock_karaoke.rename_singer("Dvae", "Dave") == "adopt"
        mock_karaoke.singer_manager.rename.assert_not_called()

    def test_a_placeholder_name_is_reserved(self, mock_karaoke):
        assert mock_karaoke.rename_singer("Dvae", "Pikaraoke") == "reserved"
        assert mock_karaoke.rename_singer("Randomizer", "Davey") == "reserved"

    def test_a_change_of_casing_renames_the_row(self, mock_karaoke):
        mock_karaoke.singer_manager.find.side_effect = lambda n: (
            self._row(1, "dave") if n.lower() == "dave" else None
        )
        mock_karaoke.queue_manager.enqueue("/songs/s1---abc.mp4", "dave")
        assert mock_karaoke.rename_singer("dave", "Dave") == "renamed"
        assert mock_karaoke.queue_manager.queue[0]["user"] == "Dave"
        mock_karaoke.singer_manager.rename.assert_called_once_with("dave", "Dave")


class TestMergeSingers:
    """The admin merge, folding the loser's queue, screen and data into the survivor."""

    def test_a_merge_moves_the_queue_screen_and_data(self, mock_karaoke):
        mock_karaoke.singer_manager.merge.return_value = True
        mock_karaoke.queue_manager.enqueue("/songs/s1---abc.mp4", "Dvae")
        mock_karaoke.playback_controller.now_playing_user = "Dvae"
        mock_karaoke.play_history._current_performer = "Dvae"

        assert mock_karaoke.merge_singers("Dvae", "Dave") == "merged"
        assert mock_karaoke.queue_manager.queue[0]["user"] == "Dave"
        assert mock_karaoke.playback_controller.now_playing_user == "Dave"
        assert mock_karaoke.play_history._current_performer == "Dave"
        mock_karaoke.singer_manager.merge.assert_called_once_with("Dvae", "Dave")

    def test_a_refused_merge_moves_nothing(self, mock_karaoke):
        mock_karaoke.singer_manager.merge.return_value = False
        mock_karaoke.queue_manager.enqueue("/songs/s1---abc.mp4", "Dvae")
        assert mock_karaoke.merge_singers("Ghost", "Dave") == "unknown"
        assert mock_karaoke.queue_manager.queue[0]["user"] == "Dvae"

    def test_a_placeholder_is_reserved(self, mock_karaoke):
        assert mock_karaoke.merge_singers("Dvae", "Pikaraoke") == "reserved"
        assert mock_karaoke.merge_singers("Randomizer", "Dave") == "reserved"
        mock_karaoke.singer_manager.merge.assert_not_called()


@pytest.fixture
def karaoke(mock_karaoke):
    """The mock's queue over the real singers table and play history."""
    k = mock_karaoke
    k.singer_manager = SingerManager(k.db, k.events, lambda path: path)
    k.play_history = PlayHistoryManager(k.db, k.events, k.singer_manager)
    yield k
    k.db.close()


class TestSmartQueueFollowsTheSinger:
    """Renames and merges rebalance once every trace of the old name has moved."""

    @staticmethod
    def _sing(k, singers):
        """Have each singer sing a song through, in turn."""
        for singer in singers.split():
            k.play_history.record_play(None, None, singer, "A Song")
            k.events.emit("song_ended", "complete")

    @staticmethod
    def _queue_unbalanced(k, singers):
        k.preferences.set("enable_fair_queue", False)
        for number, singer in enumerate(singers.split()):
            k.queue_manager.enqueue(f"/songs/s{number}---abc.mp4", singer)
        k.preferences.set("enable_fair_queue", True)

    @staticmethod
    def _announced(k):
        """The running order as each later event goes out, by event name."""
        return record_events(k.events, *QUEUE_ANNOUNCEMENTS, snapshot=lambda: _singers(k))

    def test_a_renamed_singer_keeps_the_turns_they_have_had(self, karaoke):
        """Under a name history did not know, Davey would go first as a newcomer."""
        self._sing(karaoke, "Bob Dvae")
        self._queue_unbalanced(karaoke, "Randomizer Dvae Bob")
        announced = self._announced(karaoke)

        assert karaoke.rename_singer("Dvae", "Davey") == "renamed"

        assert announced == [
            ("queue_update", "Randomizer Bob Davey"),
            ("now_playing_update", "Randomizer Bob Davey"),
        ]

    def test_a_singer_renamed_on_screen_is_still_having_their_turn(self, karaoke):
        karaoke.playback_controller.now_playing_user = "Dvae"
        self._queue_unbalanced(karaoke, "Randomizer Dvae Bob")

        karaoke.rename_singer("Dvae", "Davey")

        assert _singers(karaoke) == "Randomizer Bob Davey"

    def test_a_merged_singer_has_had_the_turns_of_both_names(self, karaoke):
        """Dave alone had waited longest; Dvae sang last."""
        self._sing(karaoke, "Dave Bob Dvae")
        self._queue_unbalanced(karaoke, "Randomizer Dave Dvae Bob Dave")
        announced = self._announced(karaoke)

        assert karaoke.merge_singers("Dvae", "Dave") == "merged"

        assert announced == [
            ("queue_update", "Randomizer Bob Dave Dave Dave"),
            ("now_playing_update", "Randomizer Bob Dave Dave Dave"),
        ]

    def test_a_singer_merged_on_screen_is_still_having_their_turn(self, karaoke):
        self._sing(karaoke, "Dvae Dave Bob")
        karaoke.playback_controller.now_playing_user = "Dvae"
        self._queue_unbalanced(karaoke, "Randomizer Dave Bob")

        karaoke.merge_singers("Dvae", "Dave")

        assert _singers(karaoke) == "Randomizer Bob Dave"

    def test_with_the_setting_off_neither_reorders_the_queue(self, karaoke):
        self._sing(karaoke, "Dave Bob Dvae")
        self._queue_unbalanced(karaoke, "Randomizer Dvae Dave Bob")
        karaoke.preferences.set("enable_fair_queue", False)

        karaoke.rename_singer("Dvae", "Davey")
        assert _singers(karaoke) == "Randomizer Davey Dave Bob"

        karaoke.merge_singers("Davey", "Dave")
        assert _singers(karaoke) == "Randomizer Dave Dave Bob"

    def test_a_device_taking_a_new_name_leaves_the_order_alone(self, karaoke):
        """Nothing moved and nothing is announced, so no reorder may go unseen."""
        self._queue_unbalanced(karaoke, "Ann Ann Bob")

        assert karaoke.rename_singer("Dvae", "Davey") == "adopt"

        assert _singers(karaoke) == "Ann Ann Bob"


class TestSongAddedAsAnotherEnds:
    """end_song clears the screen, then sleeps before history hears of the end.

    A song added meanwhile rebalances the queue with the singer in neither place.
    """

    PLAYBACK = "17264398115502847361"

    @pytest.fixture
    def karaoke(self, karaoke):
        """The real playback controller, with only the stream itself mocked."""
        karaoke.playback_controller = PlaybackController(
            karaoke.preferences, karaoke.events, lambda path, remove_youtube_id=True: path
        )
        karaoke.playback_controller.stream_manager = MagicMock()
        return karaoke

    def _put_on_screen(self, k, singer):
        playback = k.playback_controller
        playback.claim("/songs/on-screen---abc.mp4", singer)
        playback.now_playing = "On Screen"
        playback.playback_id = self.PLAYBACK
        playback.start_song(self.PLAYBACK)
        k.play_history.record_play(None, None, singer, "On Screen")

    @staticmethod
    def _add_during_cleanup(k, singer, end):
        """Run `end`, with `singer` adding a song while it cleans up the stream."""

        def add(_seconds):
            assert k.playback_controller.now_playing_user is None
            k.queue_manager.enqueue("/songs/late---abc.mp4", singer)

        with patch("pikaraoke.lib.playback_controller.time.sleep", side_effect=add):
            end()

    def _end(self, k, reason):
        return lambda: k.playback_controller.end_song(reason, self.PLAYBACK)

    @staticmethod
    def _queue(k, singers):
        for singer in singers.split():
            k.queue_manager.enqueue(f"/songs/s{len(k.queue_manager.queue)}---abc.mp4", singer)

    def test_a_regular_has_had_the_turn_that_is_ending(self, karaoke):
        for singer in ("Ann", "Bob"):
            karaoke.play_history.record_play(None, None, singer, "A Song")
            karaoke.events.emit("song_ended", "complete")
        self._queue(karaoke, "Randomizer Ann Bob")
        self._put_on_screen(karaoke, "Ann")

        self._add_during_cleanup(karaoke, "Randomizer", self._end(karaoke, "complete"))

        assert _singers(karaoke) == "Randomizer Bob Ann Randomizer"

    def test_a_first_timer_is_no_longer_a_newcomer(self, karaoke):
        self._queue(karaoke, "Randomizer Ann Bob")
        self._put_on_screen(karaoke, "Ann")

        self._add_during_cleanup(karaoke, "Cat", self._end(karaoke, "complete"))

        assert _singers(karaoke) == "Randomizer Bob Ann Cat"

    def test_the_turn_ending_does_not_count_towards_the_song_limit(self, karaoke):
        """Once off the screen it frees a place, though history has yet to settle it."""
        karaoke.preferences.set("limit_user_songs_by", 1)
        self._put_on_screen(karaoke, "Ann")
        assert karaoke.queue_manager.is_user_limited("Ann")

        self._add_during_cleanup(karaoke, "Ann", self._end(karaoke, "complete"))

        assert _singers(karaoke) == "Ann"

    def test_an_early_skip_leaves_a_first_timer_a_newcomer(self, karaoke):
        """They hold the stage only until history settles that the song was not sung."""
        self._queue(karaoke, "Randomizer Ann Bob")
        self._put_on_screen(karaoke, "Ann")

        self._add_during_cleanup(karaoke, "Randomizer", karaoke.skip)
        self._put_on_screen(karaoke, "Dee")
        self._queue(karaoke, "Dee")
        assert _singers(karaoke) == "Randomizer Bob Dee Ann Randomizer"

    def test_a_transposed_song_is_its_singers_turn_until_it_is_back(self, karaoke):
        self._queue(karaoke, "Randomizer Ann Bob")
        self._put_on_screen(karaoke, "Ann")

        self._add_during_cleanup(karaoke, "Cat", lambda: karaoke.transpose_current(2))
        assert _singers(karaoke) == "Ann Randomizer Bob Cat Ann"

        self._queue(karaoke, "Dee")
        assert _singers(karaoke) == "Ann Randomizer Bob Cat Dee Ann"

    def test_a_restarted_song_the_host_drops_is_nobodys_turn(self, karaoke):
        """Re-cued to wait and then deleted, it was never sung."""
        karaoke.preferences.set("autoplay", False)
        self._put_on_screen(karaoke, "Ann")
        self._add_during_cleanup(karaoke, "Randomizer", karaoke.restart)
        assert _singers(karaoke) == "Ann Randomizer"

        karaoke.skip()
        self._queue(karaoke, "Ann Bob")

        assert _singers(karaoke) == "Randomizer Ann Bob"


class TestSingerRenamedWhileTheirSongLoads:
    """play_file blocks for seconds on the buffer, while requests are still served."""

    SONG = "/songs/loading---abc.mp4"

    @pytest.fixture
    def karaoke(self, karaoke):
        """A run loop that starts the queued song and stops after one pass."""
        k = karaoke
        k.url = "http://test"
        k.preferences.set("splash_delay", 0)
        k.playback_controller = PlaybackController(
            k.preferences, k.events, lambda path, remove_youtube_id=True: path
        )
        k.handle_run_loop = k.stop
        k.queue_manager.enqueue(self.SONG, "Dvae")
        return k

    def _run(self, k, on_loading_shown=lambda: None, on_buffering=lambda: None):
        """Start the queued song, acting as it is announced and as it buffers."""

        def buffer(*_args):
            on_buffering()
            k.playback_controller.is_playing = True
            return PlaybackResult(success=True, stream_uid="1726439811", stream_url="/s.m3u8")

        def push(event, payload=None, **_kwargs):
            # Still the queued name, so once renamed this does not come round again.
            loading = event == "now_playing" and payload["now_loading"]
            if loading and payload["now_playing_user"] == "Dvae":
                on_loading_shown()

        k.playback_controller.stream_manager = MagicMock()
        k.playback_controller.stream_manager.play_file.side_effect = buffer
        k.socketio = MagicMock()
        k.socketio.emit.side_effect = push
        with patch("pikaraoke.lib.playback_controller.os.path.isfile", return_value=True):
            k.run()

    @staticmethod
    def _performers(k):
        return [play["performer"] for play in k.play_history.get_plays()]

    @pytest.mark.parametrize("moment", ["on_loading_shown", "on_buffering"])
    def test_the_play_is_recorded_under_the_new_name(self, karaoke, moment):
        self._run(karaoke, **{moment: lambda: karaoke.rename_singer("Dvae", "Davey")})

        assert karaoke.playback_controller.now_playing_user == "Davey"
        assert self._performers(karaoke) == ["Davey"]

    def test_the_play_is_recorded_under_the_name_merged_into(self, karaoke):
        for name in ("Dvae", "Dave"):
            karaoke.singer_manager.get_or_create(name)

        self._run(karaoke, on_buffering=lambda: karaoke.merge_singers("Dvae", "Dave"))

        assert karaoke.playback_controller.now_playing_user == "Dave"
        assert self._performers(karaoke) == ["Dave"]

    def test_a_restart_is_still_the_same_play(self, karaoke):
        karaoke.play_history.record_play(None, None, "Dvae", "loading")
        karaoke.events.emit("song_ended", "transpose")

        self._run(karaoke, on_buffering=lambda: karaoke.rename_singer("Dvae", "Davey"))

        assert self._performers(karaoke) == ["Davey"]

    def test_a_song_skipped_as_it_starts_does_not_stop_the_run_loop(self, karaoke):
        """The skip clears the singer before the play is recorded."""
        controller = karaoke.playback_controller
        start = controller.play_file

        def start_then_skip(*args):
            result = start(*args)
            controller.skip()
            return result

        with patch.object(controller, "play_file", side_effect=start_then_skip):
            self._run(karaoke)

        assert self._performers(karaoke) == ["Dvae"]


class TestDeleteSinger:
    """The admin delete, erasing a singer and their plays in one act."""

    def test_a_delete_clears_the_plays_then_removes_the_row(self, mock_karaoke):
        mock_karaoke.singer_manager.find.return_value = {"id": 7, "name": "Dave"}
        mock_karaoke.singer_manager.delete_singer.return_value = True

        assert mock_karaoke.delete_singer("Dave") is True
        # The plays go first, then the row -- the foreign key forbids the reverse.
        assert mock_karaoke.play_history.cleared_singer_plays == 7
        mock_karaoke.singer_manager.delete_singer.assert_called_once_with("Dave")

    def test_an_unknown_singer_touches_nothing(self, mock_karaoke):
        mock_karaoke.singer_manager.find.return_value = None
        assert mock_karaoke.delete_singer("Ghost") is False
        assert mock_karaoke.play_history.cleared_singer_plays is None
        mock_karaoke.singer_manager.delete_singer.assert_not_called()

    def test_a_placeholder_is_refused_before_its_plays_are_cleared(self, mock_karaoke):
        # Randomizer and Pikaraoke have plays of their own; the refusal has to come
        # before clear_singer_plays, or their history would be wiped regardless.
        assert mock_karaoke.delete_singer("Randomizer") is False
        assert mock_karaoke.delete_singer("Pikaraoke") is False
        assert mock_karaoke.play_history.cleared_singer_plays is None
        mock_karaoke.singer_manager.find.assert_not_called()
        mock_karaoke.singer_manager.delete_singer.assert_not_called()
