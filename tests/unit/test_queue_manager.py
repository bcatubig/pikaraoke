"""Unit tests for QueueManager in isolation.

These tests verify the QueueManager class independently of the Karaoke class,
ensuring queue logic is correct and maintainable.
"""

import pytest

from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.lib.queue_manager import QueueManager
from tests.conftest import QUEUE_ANNOUNCEMENTS, record_events


def extract_title(path: str, *args) -> str:
    """Extract title from song path for testing."""
    return path.split("/")[-1].split("---")[0]


@pytest.fixture
def events():
    """Create an EventSystem instance."""
    return EventSystem()


@pytest.fixture
def preferences(tmp_path):
    """Create a PreferenceManager with a temporary config file."""
    return PreferenceManager(config_file_path=str(tmp_path / "config.ini"))


@pytest.fixture
def queue_manager(preferences, events):
    """Create a QueueManager instance with real dependencies."""
    return QueueManager(
        preferences=preferences,
        events=events,
        get_now_playing_user=lambda: None,
        filename_from_path=extract_title,
        get_available_songs=lambda: [
            "/songs/song1---abc.mp4",
            "/songs/song2---def.mp4",
            "/songs/song3---ghi.mp4",
        ],
    )


class TestQueueManagerInitialization:
    """Test QueueManager initialization."""

    def test_initializes_with_empty_queue(self, queue_manager):
        """QueueManager should start with an empty queue."""
        assert queue_manager.queue == []


class TestQueueManagerEnqueue:
    """Test enqueue functionality."""

    def test_enqueue_adds_song_to_empty_queue(self, queue_manager):
        """Enqueuing a song should add it to the queue."""
        result = queue_manager.enqueue("/songs/test---abc.mp4", "User1")

        assert isinstance(result, list)
        assert result[0] is True
        assert len(queue_manager.queue) == 1
        assert queue_manager.queue[0]["file"] == "/songs/test---abc.mp4"
        assert queue_manager.queue[0]["user"] == "User1"

    def test_enqueue_emits_song_queued_with_the_path(self, queue_manager, events):
        """A duration subscriber probes this path while the song waits."""
        queued = []
        events.on("song_queued", queued.append)
        queue_manager.enqueue("/songs/test---abc.mp4", "User1")
        assert queued == ["/songs/test---abc.mp4"]

    def test_rejected_enqueue_emits_no_song_queued(self, queue_manager, events):
        """A duplicate is not added, so nothing should probe it."""
        queue_manager.enqueue("/songs/test---abc.mp4", "User1")
        queued = []
        events.on("song_queued", queued.append)
        queue_manager.enqueue("/songs/test---abc.mp4", "User2")
        assert queued == []

    def test_enqueue_prevents_duplicates(self, queue_manager):
        """Enqueuing the same song twice should fail."""
        queue_manager.enqueue("/songs/test---abc.mp4", "User1")
        result = queue_manager.enqueue("/songs/test---abc.mp4", "User2")

        assert isinstance(result, list)
        assert result[0] is False
        assert "already in" in result[1].lower()
        assert len(queue_manager.queue) == 1

    def test_enqueue_respects_user_limit(self, preferences, events):
        """Enqueuing should fail when user limit is reached."""
        preferences.set("limit_user_songs_by", 2)
        qm = QueueManager(
            preferences=preferences,
            events=events,
            get_now_playing_user=lambda: None,
            filename_from_path=extract_title,
            get_available_songs=lambda: [],
        )

        qm.enqueue("/songs/song1---abc.mp4", "LimitedUser")
        qm.enqueue("/songs/song2---def.mp4", "LimitedUser")
        result = qm.enqueue("/songs/song3---ghi.mp4", "LimitedUser")

        assert isinstance(result, list)
        assert result[0] is False
        assert len(qm.queue) == 2

    def test_enqueue_to_front_inserts_at_beginning(self, queue_manager):
        """Enqueuing with add_to_front should insert at position 0."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2", add_to_front=True)

        assert len(queue_manager.queue) == 2
        assert queue_manager.queue[0]["file"] == "/songs/song2---def.mp4"
        assert queue_manager.queue[1]["file"] == "/songs/song1---abc.mp4"

    def test_enqueue_with_semitones(self, queue_manager):
        """Enqueuing should store the semitones value."""
        queue_manager.enqueue("/songs/test---abc.mp4", "User1", semitones=3)

        assert queue_manager.queue[0]["semitones"] == 3

    def test_enqueue_emits_queue_update(self, queue_manager):
        """Enqueuing should emit queue_update event."""
        captured = []
        queue_manager._events.on("queue_update", lambda: captured.append(True))
        queue_manager.enqueue("/songs/test---abc.mp4", "User1")

        assert len(captured) == 1

    def test_enqueue_emits_now_playing_update(self, queue_manager):
        """Enqueuing should emit now_playing_update event."""
        captured = []
        queue_manager._events.on("now_playing_update", lambda: captured.append(True))
        queue_manager.enqueue("/songs/test---abc.mp4", "User1")

        assert len(captured) == 1


class Stage:
    """A smart queue with a stage in front of it, driven the way a night runs.

    Songs are named "A1", "A2" and so on, for the singer and their nth song.
    """

    def __init__(self, preferences, events):
        # This session's singers, whoever sang longest ago first.
        self.sung: list[str] = []
        self.on_screen: str | None = None
        self._songs_added: dict[str, int] = {}
        self._preferences = preferences
        preferences.set("enable_fair_queue", True)
        self.qm = QueueManager(
            preferences=preferences,
            events=events,
            get_now_playing_user=lambda: self.on_screen,
            filename_from_path=extract_title,
            get_singing_order=lambda: [singer.lower() for singer in self.sung],
        )

    def add(self, singers: str, **kwargs) -> None:
        """Queue one song for each of the space-separated singers, in turn."""
        for singer in singers.split():
            number = self._songs_added.get(singer, 0) + 1
            self._songs_added[singer] = number
            self.qm.enqueue(f"/songs/{singer}{number}---abc.mp4", singer, **kwargs)

    def add_unbalanced(self, singers: str) -> None:
        """Queue songs with the setting off, as they stand before it is turned on."""
        self._preferences.set("enable_fair_queue", False)
        self.add(singers)
        self._preferences.set("enable_fair_queue", True)

    def delete(self, title: str) -> None:
        self.qm.queue_edit(f"/songs/{title}---abc.mp4", "delete")

    def move(self, title: str, *actions: str) -> None:
        """Move a song by hand with the queue page's menu actions, in turn."""
        song = f"/songs/{title}---abc.mp4"
        menu = {"top": self.qm.move_to_top, "bottom": self.qm.move_to_bottom}
        for action in actions:
            if action in menu:
                menu[action](song)
            else:
                self.qm.queue_edit(song, action)

    def unpin(self, title: str) -> bool:
        return self.qm.queue_edit(f"/songs/{title}---abc.mp4", "unpin")

    def play_next(self) -> str:
        """Finish the song on screen and start the next, returning its singer."""
        if self.on_screen:
            self.sung = [s for s in self.sung if s != self.on_screen] + [self.on_screen]
        self.on_screen = self.qm.pop_next()["user"]
        return self.on_screen

    @property
    def singers(self) -> str:
        return " ".join(item["user"] for item in self.qm.queue)

    @property
    def titles(self) -> str:
        return " ".join(item["title"] for item in self.qm.queue)

    @property
    def pins(self) -> str:
        """The titles in order, each pinned one marked with an asterisk."""
        return " ".join(item["title"] + "*" * item["pinned"] for item in self.qm.queue)


@pytest.fixture
def stage(preferences, events):
    return Stage(preferences, events)


class TestSmartQueue:
    """Adding a song puts the whole queue in order, so singers take turns."""

    def test_a_newcomer_joining_a_lopsided_queue_balances_all_of_it(self, stage):
        stage.add_unbalanced("A A A A B B")
        stage.add("C")
        assert stage.singers == "A B C A B A A"

    def test_random_songs_wait_until_no_singer_is_waiting(self, stage):
        stage.add("Randomizer Randomizer Randomizer")
        stage.add("A B")
        assert stage.titles == "Randomizer1 A1 B1 Randomizer2 Randomizer3"

    def test_newcomers_alternate_with_waiting_regulars(self, stage):
        stage.sung = ["B", "C", "A"]
        stage.add("B C A")
        stage.add("D E F G")
        assert stage.singers == "B D C E A F G"

    def test_a_random_song_waits_behind_a_singers_every_song(self, stage):
        stage.add("Randomizer Randomizer A A Pikaraoke")
        assert stage.titles == "Randomizer1 A1 A2 Randomizer2 Pikaraoke1"

    @pytest.mark.parametrize("before", ["A", "A A A B", "Randomizer A B"])
    def test_the_song_up_next_never_moves(self, stage, before):
        stage.sung = ["C", "A"]
        stage.add_unbalanced(before)
        up_next = stage.qm.queue[0]
        stage.add("C D B")
        assert stage.qm.queue[0] is up_next

    def test_whoever_sang_longest_ago_goes_first(self, stage):
        stage.sung = ["C", "B", "A"]
        stage.add("Randomizer A B C")
        assert stage.singers == "Randomizer C B A"

    def test_the_singer_on_screen_has_had_their_turn(self, stage):
        """Whether or not they had sung before, and whatever the casing."""
        stage.sung = ["Alice", "Bob"]
        stage.on_screen = "ALICE"
        stage.add("Randomizer alice Bob Carol")
        assert stage.singers == "Randomizer Carol Bob alice"

    def test_a_first_timer_on_screen_is_no_longer_a_newcomer(self, stage):
        stage.on_screen = "A"
        stage.add("Randomizer A B C")
        assert stage.singers == "Randomizer B A C"

    def test_a_filler_song_on_screen_is_nobodys_turn(self, stage):
        stage.sung = ["Randomizer", "A"]
        stage.on_screen = "Randomizer"
        stage.add("Randomizer A B")
        assert stage.singers == "Randomizer B A"

    def test_casing_does_not_split_a_singer_in_two(self, stage):
        stage.add("Mike mike MIKE Ana")
        assert stage.singers == "Mike Ana mike MIKE"

    def test_a_singer_skipped_before_it_counted_is_still_a_newcomer(self, stage):
        stage.sung = ["A", "B"]
        stage.add("C")
        stage.qm.pop_next()  # Skipped: neither on screen nor in history.
        stage.add("Randomizer A B C")
        assert stage.singers == "Randomizer C A B"

    def test_a_latecomer_adding_one_song_at_a_time_gets_no_extra_turns(self, stage):
        """Everyone queues another song as theirs starts, C having arrived last."""
        stage.sung = ["B", "A"]
        stage.add("B A C")
        played = []
        for _ in range(8):
            singer = stage.play_next()
            played.append(singer)
            stage.add(singer)
        assert " ".join(played) == "B C A B C A B C"

    def test_a_latecomer_cannot_sing_twice_running_past_a_backlog(self, stage):
        """The case that used to play C C C B."""
        stage.sung = ["A", "B"]
        stage.add("A B A B A B C")
        played = []
        for _ in range(6):
            singer = stage.play_next()
            played.append(singer)
            if singer == "C":
                stage.add("C")
        assert " ".join(played) == "A C B A C B"

    def test_a_singers_songs_keep_their_order_and_keys(self, stage):
        stage.add("A", semitones=1)
        stage.add("A", semitones=2)
        stage.add("A", semitones=-3)
        stage.add("B", semitones=4)
        assert [(item["title"], item["semitones"]) for item in stage.qm.queue] == [
            ("A1", 1),
            ("B1", 4),
            ("A2", 2),
            ("A3", -3),
        ]

    def test_rebalancing_again_changes_nothing(self, stage):
        stage.sung = ["B", "C", "A"]
        stage.on_screen = "C"
        stage.add_unbalanced("Randomizer A A B D D C E B Pikaraoke F D A")
        stage.qm.rebalance()
        balanced = stage.titles
        stage.qm.rebalance()
        assert stage.titles == balanced

    def test_adding_to_the_front_does_not_rebalance(self, stage):
        """How the song on screen is restarted."""
        stage.add_unbalanced("A A B")
        stage.add("C", add_to_front=True)
        assert stage.singers == "C A A B"

    def test_restarting_a_song_does_not_cost_the_next_singer_their_place(self, stage):
        """H is up next, though B and C have waited longer."""
        stage.sung = ["B", "C", "H", "A"]
        stage.add("H B C")
        stage.add("A", add_to_front=True)
        stage.add("D")
        assert stage.titles == "A1 H1 D1 B1 C1"

    def test_a_batch_of_random_songs_stays_behind_the_singers(self, preferences, events):
        preferences.set("enable_fair_queue", True)
        qm = QueueManager(
            preferences=preferences,
            events=events,
            filename_from_path=extract_title,
            get_available_songs=lambda: ["/songs/r1---abc.mp4", "/songs/r2---def.mp4"],
        )
        qm.enqueue("/songs/a1---abc.mp4", "A")
        qm.queue_add_random(2)
        qm.enqueue("/songs/a2---def.mp4", "A")
        assert [item["user"] for item in qm.queue] == ["A", "A", "Randomizer", "Randomizer"]

    def test_a_singer_who_loses_a_song_keeps_their_turn(self, stage):
        stage.add("A B C A B C")
        stage.delete("B1")
        assert stage.titles == "A1 C1 B2 A2 C2"

    def test_deleting_the_first_song_locks_the_one_behind_it(self, stage):
        """Even when somebody else has waited longer."""
        stage.sung = ["B", "A"]
        stage.add_unbalanced("C A A B")
        stage.delete("C1")
        assert stage.titles == "A1 B1 A2"

    def test_taking_the_next_song_does_not_rebalance(self, stage):
        stage.add_unbalanced("A A A B")
        stage.play_next()
        assert stage.titles == "A2 A3 B1"

    def test_deleting_a_song_notifies_nobody(self, stage, events):
        stage.add("A B C A B C")
        notifications = []
        events.on("notification", lambda *args: notifications.append(args))
        stage.delete("B1")
        assert notifications == []

    def test_with_the_setting_off_songs_are_added_to_the_end(self, stage):
        stage.sung = ["A"]
        stage.add_unbalanced("Randomizer A A B")
        assert stage.titles == "Randomizer1 A1 A2 B1"

    def test_with_the_setting_off_a_delete_keeps_the_order(self, stage, preferences):
        stage.add_unbalanced("A A A B")
        preferences.set("enable_fair_queue", False)
        stage.delete("A1")
        assert stage.titles == "A2 A3 B1"

    def test_turning_the_setting_on_balances_the_queue_and_announces_it(
        self, stage, preferences, events
    ):
        """Announced after the reorder, so that open queue pages fetch the new order."""
        stage.add_unbalanced("A A A A B B")
        seen = record_events(events, *QUEUE_ANNOUNCEMENTS, snapshot=lambda: stage.singers)

        preferences.set("enable_fair_queue", True)
        stage.qm.smart_queue_setting_changed()

        assert seen == [
            ("queue_update", "A B A B A A"),
            ("now_playing_update", "A B A B A A"),
        ]

    def test_turning_the_setting_off_keeps_the_order(self, stage, preferences):
        stage.add_unbalanced("A A A B")
        preferences.set("enable_fair_queue", False)
        stage.qm.smart_queue_setting_changed()
        assert stage.titles == "A1 A2 A3 B1"


class TestPinnedSongs:
    """A song the host moves stays where the host put it."""

    def test_a_queued_song_starts_out_unpinned(self, stage):
        stage.add("A B")
        stage.add("C", add_to_front=True)
        assert [item["pinned"] for item in stage.qm.queue] == [False, False, False]

    @pytest.mark.parametrize(
        "action, expected",
        [
            ("up", "A1 C1* B1 D1"),
            ("down", "A1 B1 D1 C1*"),
            ("top", "C1* A1 B1 D1"),
            ("bottom", "A1 B1 D1 C1*"),
        ],
    )
    def test_moving_a_song_pins_it(self, stage, action, expected):
        stage.add("A B C D")
        stage.move("C1", action)
        assert stage.pins == expected

    def test_dragging_a_song_pins_it(self, stage):
        stage.add("A B C D")
        assert stage.qm.reorder(3, 1)
        assert stage.pins == "A1 D1* B1 C1"

    def test_a_move_that_changes_nothing_does_not_pin(self, stage):
        stage.add("A B C")
        stage.move("A1", "up", "top")
        stage.move("C1", "down", "bottom")
        stage.qm.reorder(1, 1)
        assert stage.pins == "A1 B1 C1"

    def test_with_the_setting_off_a_move_does_not_pin(self, stage, preferences):
        stage.add("A B C")
        preferences.set("enable_fair_queue", False)
        stage.move("C1", "up")
        assert stage.pins == "A1 C1 B1"

    def test_a_move_leaves_the_other_songs_alone(self, stage):
        """Even those the next rebalance is going to reorder."""
        stage.add_unbalanced("A A A B")
        stage.move("A3", "up")
        assert stage.pins == "A1 A3* A2 B1"

    def test_a_pinned_song_keeps_its_place_when_songs_are_added(self, stage):
        stage.add("A B A B")
        stage.move("A2", "up")
        stage.add("C")
        assert stage.pins == "A1 A2* B1 C1 B2"

    def test_a_newcomer_goes_around_a_pinned_song(self, stage):
        stage.add("A B C A B C")
        stage.move("C1", "up", "down")
        stage.add("D")
        assert stage.pins == "A1 B1 C1* D1 A2 B2 C2"

    def test_a_pinned_song_is_its_singers_turn(self, stage):
        stage.add("A B A B")
        stage.move("A2", "up")
        stage.add("A")
        assert stage.pins == "A1 A2* B1 B2 A3"

    def test_a_pinned_song_advances_as_songs_ahead_of_it_play(self, stage):
        stage.add("A B C A B C")
        stage.move("C2", "up", "up")
        stage.play_next()
        stage.add("D")
        assert stage.pins == "B1 A2 C2* D1 B2 C1"

    def test_a_pinned_song_advances_as_songs_ahead_of_it_are_deleted(self, stage):
        stage.add("A B C A B C")
        stage.move("C2", "up", "up")
        stage.delete("B1")
        assert stage.pins == "A1 C1 C2* B2 A2"

    def test_songs_added_later_can_land_behind_one_moved_to_the_bottom(self, stage):
        stage.add("A B A B")
        stage.move("A2", "bottom")
        stage.add("C D")
        assert stage.pins == "A1 B1 C1 A2* D1 B2"

    def test_moving_a_song_past_a_pinned_one_shifts_it_by_one(self, stage):
        """It is then pinned where it ended up."""
        stage.add("A B C D")
        stage.move("D1", "up")
        stage.move("C1", "up")
        stage.move("B1", "down", "down")
        assert stage.pins == "A1 C1* D1* B1*"
        stage.add("A E")
        assert stage.pins == "A1 C1* D1* B1* E1 A2"

    def test_a_pinned_random_song_plays_ahead_of_waiting_singers(self, stage):
        stage.add("A B Randomizer")
        stage.move("Randomizer1", "up")
        stage.add("C")
        assert stage.pins == "A1 Randomizer1* B1 C1"

    def test_rebalancing_again_with_pins_changes_nothing(self, stage):
        stage.sung = ["B", "C", "A"]
        stage.on_screen = "C"
        stage.add_unbalanced("Randomizer A A B D D C E B Pikaraoke F D A")
        stage.move("D2", "up", "up")
        stage.move("Pikaraoke1", "up")
        stage.move("A2", "bottom")
        stage.qm.rebalance()
        balanced = stage.pins
        assert balanced.count("*") == 3
        stage.qm.rebalance()
        assert stage.pins == balanced

    def test_unpinning_a_song_rebalances_the_queue_and_announces_it(self, stage, events):
        stage.add("A B A B")
        stage.move("A2", "up")
        seen = record_events(events, *QUEUE_ANNOUNCEMENTS, snapshot=lambda: stage.pins)

        assert stage.unpin("A2")

        assert seen == [
            ("queue_update", "A1 B1 A2 B2"),
            ("now_playing_update", "A1 B1 A2 B2"),
        ]

    def test_unpinning_one_song_leaves_the_other_pins(self, stage):
        stage.add("A B A B")
        stage.move("A2", "up")
        stage.move("B1", "bottom")
        stage.unpin("A2")
        assert stage.pins == "A1 B2 A2 B1*"

    def test_a_song_that_is_not_queued_cannot_be_unpinned(self, stage):
        stage.add("A")
        assert not stage.unpin("B1")

    def test_turning_the_setting_off_clears_the_pins_and_keeps_the_order(self, stage, preferences):
        stage.add("A B A B")
        stage.move("A2", "up")
        preferences.set("enable_fair_queue", False)
        stage.qm.smart_queue_setting_changed()
        assert stage.pins == "A1 A2 B1 B2"

    def test_turning_the_setting_back_on_does_not_bring_pins_back(self, stage, preferences):
        stage.add("A B A B")
        stage.move("A2", "up")
        for value in (False, True):
            preferences.set("enable_fair_queue", value)
            stage.qm.smart_queue_setting_changed()
        assert stage.pins == "A1 B1 A2 B2"


class TestQueueManagerEdit:
    """Test queue editing functionality."""

    def test_queue_edit_move_up(self, queue_manager):
        """Moving a song up should shift it forward in queue."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")
        queue_manager.enqueue("/songs/song3---ghi.mp4", "User3")

        result = queue_manager.queue_edit("/songs/song3---ghi.mp4", "up")

        assert result is True
        assert queue_manager.queue[1]["file"] == "/songs/song3---ghi.mp4"
        assert queue_manager.queue[2]["file"] == "/songs/song2---def.mp4"

    def test_queue_edit_move_down(self, queue_manager):
        """Moving a song down should shift it backward in queue."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")
        queue_manager.enqueue("/songs/song3---ghi.mp4", "User3")

        result = queue_manager.queue_edit("/songs/song1---abc.mp4", "down")

        assert result is True
        assert queue_manager.queue[0]["file"] == "/songs/song2---def.mp4"
        assert queue_manager.queue[1]["file"] == "/songs/song1---abc.mp4"

    def test_queue_edit_delete(self, queue_manager):
        """Deleting a song should remove it from queue."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        result = queue_manager.queue_edit("/songs/song1---abc.mp4", "delete")

        assert result is True
        assert len(queue_manager.queue) == 1
        assert queue_manager.queue[0]["file"] == "/songs/song2---def.mp4"

    def test_queue_edit_nonexistent_song(self, queue_manager):
        """Editing a nonexistent song should return False."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        result = queue_manager.queue_edit("/songs/nonexistent---xyz.mp4", "delete")

        assert result is False
        assert len(queue_manager.queue) == 1

    def test_queue_edit_requires_exact_match(self, queue_manager):
        """Queue edit should require exact path match, not partial match."""
        queue_manager.enqueue("/songs/love---abc.mp4", "User1")
        queue_manager.enqueue("/songs/love_shack---def.mp4", "User2")

        # Partial match should fail - "love" should not match "love_shack"
        result = queue_manager.queue_edit("love", "delete")
        assert result is False
        assert len(queue_manager.queue) == 2

        # Exact match should succeed
        result = queue_manager.queue_edit("/songs/love---abc.mp4", "delete")
        assert result is True
        assert len(queue_manager.queue) == 1
        assert queue_manager.queue[0]["file"] == "/songs/love_shack---def.mp4"

    def test_queue_edit_emits_events(self, queue_manager):
        """Successful queue edit should emit queue_update and now_playing_update."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        queue_updates = []
        now_playing_updates = []
        queue_manager._events.on("queue_update", lambda: queue_updates.append(True))
        queue_manager._events.on("now_playing_update", lambda: now_playing_updates.append(True))

        queue_manager.queue_edit("/songs/song1---abc.mp4", "delete")

        assert len(queue_updates) == 1
        assert len(now_playing_updates) == 1


class TestQueueManagerMoveToTopBottom:
    """Test move_to_top and move_to_bottom functionality."""

    def test_move_to_top_moves_song_to_front(self, queue_manager):
        """Moving a song to top should place it at index 0."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")
        queue_manager.enqueue("/songs/song3---ghi.mp4", "User3")

        result = queue_manager.move_to_top("/songs/song3---ghi.mp4")

        assert result is True
        assert queue_manager.queue[0]["file"] == "/songs/song3---ghi.mp4"
        assert queue_manager.queue[1]["file"] == "/songs/song1---abc.mp4"
        assert queue_manager.queue[2]["file"] == "/songs/song2---def.mp4"

    def test_move_to_top_fails_if_already_at_top(self, queue_manager):
        """Moving first song to top should return False."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        result = queue_manager.move_to_top("/songs/song1---abc.mp4")

        assert result is False
        assert queue_manager.queue[0]["file"] == "/songs/song1---abc.mp4"

    def test_move_to_top_fails_if_not_found(self, queue_manager):
        """Moving nonexistent song to top should return False."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        result = queue_manager.move_to_top("/songs/nonexistent---xyz.mp4")

        assert result is False

    def test_move_to_bottom_moves_song_to_end(self, queue_manager):
        """Moving a song to bottom should place it at last index."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")
        queue_manager.enqueue("/songs/song3---ghi.mp4", "User3")

        result = queue_manager.move_to_bottom("/songs/song1---abc.mp4")

        assert result is True
        assert queue_manager.queue[0]["file"] == "/songs/song2---def.mp4"
        assert queue_manager.queue[1]["file"] == "/songs/song3---ghi.mp4"
        assert queue_manager.queue[2]["file"] == "/songs/song1---abc.mp4"

    def test_move_to_bottom_fails_if_already_at_bottom(self, queue_manager):
        """Moving last song to bottom should return False."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        result = queue_manager.move_to_bottom("/songs/song2---def.mp4")

        assert result is False
        assert queue_manager.queue[1]["file"] == "/songs/song2---def.mp4"

    def test_move_to_bottom_fails_if_not_found(self, queue_manager):
        """Moving nonexistent song to bottom should return False."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        result = queue_manager.move_to_bottom("/songs/nonexistent---xyz.mp4")

        assert result is False

    def test_move_to_top_emits_events(self, queue_manager):
        """Successful move_to_top should emit queue_update and now_playing_update."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        queue_updates = []
        now_playing_updates = []
        queue_manager._events.on("queue_update", lambda: queue_updates.append(True))
        queue_manager._events.on("now_playing_update", lambda: now_playing_updates.append(True))

        queue_manager.move_to_top("/songs/song2---def.mp4")

        assert len(queue_updates) == 1
        assert len(now_playing_updates) == 1

    def test_move_to_bottom_emits_events(self, queue_manager):
        """Successful move_to_bottom should emit queue_update and now_playing_update."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        queue_updates = []
        now_playing_updates = []
        queue_manager._events.on("queue_update", lambda: queue_updates.append(True))
        queue_manager._events.on("now_playing_update", lambda: now_playing_updates.append(True))

        queue_manager.move_to_bottom("/songs/song1---abc.mp4")

        assert len(queue_updates) == 1
        assert len(now_playing_updates) == 1


class TestQueueManagerReorder:
    """Test queue reordering functionality."""

    def test_reorder_moves_song_forward(self, queue_manager):
        """Reordering should move a song from later position to earlier position."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")
        queue_manager.enqueue("/songs/song3---ghi.mp4", "User3")

        result = queue_manager.reorder(2, 0)

        assert result is True
        assert queue_manager.queue[0]["file"] == "/songs/song3---ghi.mp4"
        assert queue_manager.queue[1]["file"] == "/songs/song1---abc.mp4"
        assert queue_manager.queue[2]["file"] == "/songs/song2---def.mp4"

    def test_reorder_moves_song_backward(self, queue_manager):
        """Reordering should move a song from earlier position to later position."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")
        queue_manager.enqueue("/songs/song3---ghi.mp4", "User3")

        result = queue_manager.reorder(0, 2)

        assert result is True
        assert queue_manager.queue[0]["file"] == "/songs/song2---def.mp4"
        assert queue_manager.queue[1]["file"] == "/songs/song3---ghi.mp4"
        assert queue_manager.queue[2]["file"] == "/songs/song1---abc.mp4"

    def test_reorder_same_index_succeeds(self, queue_manager):
        """Reordering to the same index should succeed without changes."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        result = queue_manager.reorder(1, 1)

        assert result is True
        assert queue_manager.queue[0]["file"] == "/songs/song1---abc.mp4"
        assert queue_manager.queue[1]["file"] == "/songs/song2---def.mp4"

    def test_reorder_invalid_old_index(self, queue_manager):
        """Reordering with invalid old_index should return False."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        result = queue_manager.reorder(5, 0)

        assert result is False
        assert len(queue_manager.queue) == 1

    def test_reorder_invalid_new_index(self, queue_manager):
        """Reordering with invalid new_index should return False."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        result = queue_manager.reorder(0, 5)

        assert result is False
        assert len(queue_manager.queue) == 1

    def test_reorder_negative_index(self, queue_manager):
        """Reordering with negative index should return False."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        result = queue_manager.reorder(-1, 0)

        assert result is False

    def test_reorder_emits_events(self, queue_manager):
        """Successful reorder should emit queue_update and now_playing_update."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        queue_updates = []
        now_playing_updates = []
        queue_manager._events.on("queue_update", lambda: queue_updates.append(True))
        queue_manager._events.on("now_playing_update", lambda: now_playing_updates.append(True))

        queue_manager.reorder(1, 0)

        assert len(queue_updates) == 1
        assert len(now_playing_updates) == 1


class TestQueueManagerPopNext:
    """Test pop_next functionality."""

    def test_pop_next_returns_first_song(self, queue_manager):
        """Popping next should return the first song in queue."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        song = queue_manager.pop_next()

        assert song is not None
        assert song["file"] == "/songs/song1---abc.mp4"
        assert song["user"] == "User1"
        assert len(queue_manager.queue) == 1
        assert queue_manager.queue[0]["file"] == "/songs/song2---def.mp4"

    def test_pop_next_from_empty_queue(self, queue_manager):
        """Popping from empty queue should return None."""
        song = queue_manager.pop_next()

        assert song is None
        assert len(queue_manager.queue) == 0

    def test_pop_next_does_not_emit_queue_update(self, queue_manager):
        """Popping next should NOT emit queue_update to avoid UI flicker.

        Queue updates during playback transitions are handled by the now_playing
        event from the playback controller.
        """
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        captured = []
        queue_manager._events.on("queue_update", lambda: captured.append(True))

        queue_manager.pop_next()

        assert len(captured) == 0

    def test_pop_next_preserves_song_data(self, queue_manager):
        """Popping next should preserve all song data."""
        queue_manager.enqueue("/songs/test---abc.mp4", "TestUser", semitones=5)

        song = queue_manager.pop_next()

        assert song is not None
        assert song["file"] == "/songs/test---abc.mp4"
        assert song["user"] == "TestUser"
        assert song["semitones"] == 5
        assert song["title"] == "test"


class TestQueueManagerSetSongSemitones:
    """Test pre-setting a queued song's key."""

    def test_sets_semitones_on_queued_song(self, queue_manager):
        """Setting the key updates the matching song and reports success."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        result = queue_manager.set_song_semitones("/songs/song2---def.mp4", 3)

        assert result is True
        assert queue_manager.queue[1]["semitones"] == 3
        assert queue_manager.queue[0]["semitones"] == 0

    def test_missing_song_returns_false(self, queue_manager):
        """Setting the key of a song not in the queue reports failure."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        assert queue_manager.set_song_semitones("/songs/absent---xyz.mp4", 2) is False


class TestQueueManagerClear:
    """Test queue clearing."""

    def test_queue_clear_empties_queue(self, queue_manager):
        """Clearing the queue should remove all songs."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        queue_manager.enqueue("/songs/song2---def.mp4", "User2")

        queue_manager.queue_clear()

        assert len(queue_manager.queue) == 0

    def test_queue_clear_emits_skip_requested(self, queue_manager):
        """Clearing the queue should emit skip_requested event."""
        captured = []
        queue_manager._events.on("skip_requested", lambda: captured.append(True))
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        queue_manager.queue_clear()

        assert len(captured) == 1

    def test_queue_clear_emits_queue_update(self, queue_manager):
        """Clearing the queue should emit queue_update event."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")
        captured = []
        queue_manager._events.on("queue_update", lambda: captured.append(True))

        queue_manager.queue_clear()

        assert len(captured) == 1


class TestQueueManagerRandom:
    """Test random song addition."""

    def test_queue_add_random_adds_songs(self, queue_manager):
        """Adding random songs should populate the queue."""
        result = queue_manager.queue_add_random(2)

        assert result is True
        assert len(queue_manager.queue) == 2

    def test_queue_add_random_avoids_duplicates(self, queue_manager):
        """Random songs should not duplicate existing queue items."""
        queue_manager.enqueue("/songs/song1---abc.mp4", "User1")

        queue_manager.queue_add_random(2)

        files = [item["file"] for item in queue_manager.queue]
        assert "/songs/song1---abc.mp4" in files
        assert len(files) == 3
        assert len(set(files)) == 3  # No duplicates

    def test_queue_add_random_with_insufficient_songs(self, preferences, events):
        """Adding more random songs than available should return False."""
        qm = QueueManager(
            preferences=preferences,
            events=events,
            get_now_playing_user=lambda: None,
            filename_from_path=extract_title,
            get_available_songs=lambda: [
                "/songs/song1---abc.mp4",
                "/songs/song2---def.mp4",
            ],
        )

        result = qm.queue_add_random(5)

        assert result is False
        assert len(qm.queue) == 2


class TestQueueManagerUpdateSongPath:
    """Test carrying a queue entry over to a renamed file."""

    def test_rewrites_file_and_title_in_place(self, queue_manager):
        queue_manager.enqueue("/songs/old---abc.mp4", "User1", semitones=2)

        assert queue_manager.update_song_path("/songs/old---abc.mp4", "/songs/new---abc.mp4", "new")

        assert queue_manager.queue[0] == {
            "user": "User1",
            "file": "/songs/new---abc.mp4",
            "title": "new",
            "semitones": 2,
            "pinned": False,
        }

    def test_a_song_that_is_not_queued_changes_nothing(self, queue_manager):
        queue_manager.enqueue("/songs/other---abc.mp4", "User1")

        assert not queue_manager.update_song_path(
            "/songs/old---abc.mp4", "/songs/new---abc.mp4", "new"
        )

        assert queue_manager.queue[0]["file"] == "/songs/other---abc.mp4"

    def test_a_destination_already_queued_is_refused(self, queue_manager):
        """Two entries for one file is a state to reject, not to merge."""
        queue_manager.enqueue("/songs/old---abc.mp4", "User1")
        queue_manager.enqueue("/songs/new---abc.mp4", "User2")

        assert not queue_manager.update_song_path(
            "/songs/old---abc.mp4", "/songs/new---abc.mp4", "new"
        )

        assert queue_manager.queue[0]["file"] == "/songs/old---abc.mp4"


class TestQueueManagerHelpers:
    """Test helper methods."""

    def test_is_song_in_queue_returns_true_for_queued_song(self, queue_manager):
        """is_song_in_queue should return True for queued songs."""
        queue_manager.enqueue("/songs/test---abc.mp4", "User1")

        assert queue_manager.is_song_in_queue("/songs/test---abc.mp4") is True

    def test_is_song_in_queue_returns_false_for_new_song(self, queue_manager):
        """is_song_in_queue should return False for non-queued songs."""
        assert queue_manager.is_song_in_queue("/songs/test---abc.mp4") is False

    def test_is_user_limited_returns_false_for_pikaraoke_user(self, preferences, events):
        """Pikaraoke system user should never be limited."""
        preferences.set("limit_user_songs_by", 1)
        qm = QueueManager(
            preferences=preferences,
            events=events,
            get_now_playing_user=lambda: None,
            filename_from_path=extract_title,
            get_available_songs=lambda: [],
        )

        assert qm.is_user_limited("Pikaraoke") is False
        assert qm.is_user_limited("Randomizer") is False

    def test_is_user_limited_respects_limit(self, preferences, events):
        """is_user_limited should respect the configured limit."""
        preferences.set("limit_user_songs_by", 2)
        qm = QueueManager(
            preferences=preferences,
            events=events,
            get_now_playing_user=lambda: None,
            filename_from_path=extract_title,
            get_available_songs=lambda: [],
        )

        qm.enqueue("/songs/song1---abc.mp4", "LimitedUser")
        assert qm.is_user_limited("LimitedUser") is False

        qm.enqueue("/songs/song2---def.mp4", "LimitedUser")
        assert qm.is_user_limited("LimitedUser") is True

    def test_is_user_limited_includes_now_playing(self, preferences, events):
        """is_user_limited should count currently playing song."""
        preferences.set("limit_user_songs_by", 2)
        qm = QueueManager(
            preferences=preferences,
            events=events,
            get_now_playing_user=lambda: "LimitedUser",
            filename_from_path=extract_title,
            get_available_songs=lambda: [],
        )

        qm.enqueue("/songs/song1---abc.mp4", "LimitedUser")
        assert qm.is_user_limited("LimitedUser") is True


class TestRenameSinger:
    """Re-attributing queued items when a singer renames themselves."""

    def test_moves_every_matching_item_and_counts_them(self, queue_manager):
        queue_manager.enqueue("/songs/song1---abc.mp4", "Dvae")
        queue_manager.enqueue("/songs/song2---def.mp4", "Other")
        queue_manager.enqueue("/songs/song3---ghi.mp4", "dvae")
        moved = queue_manager.rename_singer("Dvae", "Davey")
        assert moved == 2
        users = [item["user"] for item in queue_manager.queue]
        assert users == ["Davey", "Other", "Davey"]

    def test_matches_case_insensitively(self, queue_manager):
        queue_manager.enqueue("/songs/song1---abc.mp4", "DVAE")
        assert queue_manager.rename_singer("dvae", "Davey") == 1
        assert queue_manager.queue[0]["user"] == "Davey"

    def test_a_name_with_no_items_moves_nothing(self, queue_manager):
        queue_manager.enqueue("/songs/song1---abc.mp4", "Other")
        assert queue_manager.rename_singer("Dvae", "Davey") == 0
        assert queue_manager.queue[0]["user"] == "Other"

    def test_has_user_sees_a_queued_name_case_insensitively(self, queue_manager):
        queue_manager.enqueue("/songs/song1---abc.mp4", "Dvae")
        assert queue_manager.has_user("dvae") is True
        assert queue_manager.has_user("Someone") is False
