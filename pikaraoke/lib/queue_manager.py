"""Queue management for PiKaraoke.

Handles song queue operations including enqueueing, editing, clearing,
and smart queue ordering.
"""

from __future__ import annotations

import logging
import random
from typing import Any, Callable

from flask_babel import _

from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.preference_manager import PreferenceManager

# Names the system queues under when no singer asked for the song, so they are
# exempt from per-singer limits and hold no turn in the smart queue. Public
# because a singer rename refuses either name (Karaoke.rename_singer reads it).
PLACEHOLDER_SINGERS = frozenset({"pikaraoke", "randomizer"})


class QueueManager:
    """Manages the song queue: enqueueing, editing, reordering, and smart queue ordering."""

    def __init__(
        self,
        preferences: PreferenceManager,
        events: EventSystem,
        get_now_playing_user: Callable[[], str | None] | None = None,
        filename_from_path: Callable[[str, bool], str] | None = None,
        get_available_songs: Callable[[], Any] | None = None,
        get_singing_order: Callable[[], list[str]] | None = None,
        get_open_performer: Callable[[], str | None] | None = None,
    ) -> None:
        self.queue: list[dict[str, Any]] = []
        # The last song put back at the front to restart. Matters only while it is
        # at the head of the queue, so nothing needs to clear it.
        self._recued_song: dict[str, Any] | None = None
        self._preferences = preferences
        self._events = events
        self._get_now_playing_user = get_now_playing_user
        self._filename_from_path = filename_from_path
        self._get_available_songs = get_available_songs
        self._get_singing_order = get_singing_order
        self._get_open_performer = get_open_performer

    def is_song_in_queue(self, song_path: str) -> bool:
        """Check if a song is already in the queue."""
        return any(item["file"] == song_path for item in self.queue)

    def is_user_limited(self, user: str) -> bool:
        """Check if a user has reached their queue limit."""
        limit = self._preferences.get_or_default("limit_user_songs_by")
        singer = user.lower()
        if limit == 0 or singer in PLACEHOLDER_SINGERS:
            return False

        now_playing_user = self._get_now_playing_user() if self._get_now_playing_user else None
        count = sum(1 for item in self.queue if item["user"].lower() == singer) + (
            1 if now_playing_user and now_playing_user.lower() == singer else 0
        )
        return count >= int(limit)

    def _resolve_title(self, song_path: str) -> str:
        """Get a display title from a song path."""
        if self._filename_from_path:
            return self._filename_from_path(song_path, True)
        return song_path

    def _find_song_index(self, song_path: str) -> int:
        """Find a song's index in the queue by exact path match. Returns -1 if not found."""
        for idx, item in enumerate(self.queue):
            if song_path == item["file"]:
                return idx
        return -1

    def _smart_queue_is_on(self) -> bool:
        return self._preferences.get_or_default("enable_fair_queue")

    def rebalance(self) -> None:
        """Put the queue in smart order, if the setting is on.

        Emits nothing: the caller announces the change that called for it.
        """
        if not self._smart_queue_is_on():
            return
        # Read before the queue, and nothing after it may yield (not even to log):
        # the reordered copy would bring back a song playback took meanwhile.
        singing_order = self._singing_order()
        self.queue = self._smart_order(singing_order)

    def smart_queue_setting_changed(self) -> None:
        """Bring the queue in line with the smart queue setting, and announce it.

        Turning the setting off keeps the current order, so that nothing jumps,
        and clears every pin, so that none lingers where it means nothing.
        """
        if not self._smart_queue_is_on():
            for item in self.queue:
                item["pinned"] = False
        self.rebalance()
        self._announce_change()

    def _announce_change(self) -> None:
        """Tell the queue pages, and the now-playing surfaces that show who is next."""
        self._events.emit("queue_update")
        self._events.emit("now_playing_update")

    def _singing_order(self) -> list[str]:
        """This session's singers in lower case, whoever sang longest ago first."""
        order = self._get_singing_order() if self._get_singing_order else []
        # History cannot count a song until it settles, which is shortly after the
        # song leaves the screen: whoever sang it is then only on the open play.
        for get_singer in (self._get_open_performer, self._get_now_playing_user):
            singer = get_singer() if get_singer else None
            if singer:
                order = [name for name in order if name != singer.lower()] + [singer.lower()]
        return order

    def _smart_order(self, singing_order: list[str]) -> list[dict[str, Any]]:
        """Return the queue's items reordered so that singers take turns.

        Each slot goes to the singer with fewest songs placed ahead of it, and
        among those to whoever sang longest ago. Ranking on songs sung all night
        instead would let a latecomer claim every turn they missed. Singers yet
        to sing alternate with the regulars waiting, so that a group walking in
        cannot push the regulars back by its whole headcount.
        """
        fixed, waiting, filler = self._group_songs()
        # Songs given a slot so far. Placeholders are left out: they hold no turn.
        placed = {
            singer: 0
            for singer in (item["user"].lower() for item in self.queue)
            if singer not in PLACEHOLDER_SINGERS
        }
        newcomers = placed.keys() - singing_order
        # Lower means a longer wait. Newcomers rank by queue order, regulars by history
        # and anyone given a slot by that slot. The scales never mix: ranks only break
        # ties in the rest of `priority`, and singers tied there share a scale.
        waiting_since = {singer: rank for rank, singer in enumerate(waiting) if singer in newcomers}
        waiting_since |= {singer: rank for rank, singer in enumerate(singing_order)}
        after_newcomer = False

        def priority(singer: str) -> tuple[int, bool, int]:
            out_of_step = placed[singer] == 0 and (singer in newcomers) == after_newcomer
            return placed[singer], out_of_step, waiting_since[singer]

        ordered: list[dict[str, Any]] = []
        for slot in range(len(self.queue)):
            candidates = [singer for singer, songs in waiting.items() if songs]
            if slot in fixed:
                item = fixed[slot]
            elif candidates:
                item = waiting[min(candidates, key=priority)].pop(0)
            else:
                item = filler.pop(0)
            ordered.append(item)

            singer = item["user"].lower()
            after_newcomer = singer in newcomers and placed[singer] == 0
            if singer in placed:
                placed[singer] += 1
                waiting_since[singer] = slot
        return ordered

    def _group_songs(
        self,
    ) -> tuple[dict[int, dict[str, Any]], dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
        """Split the queue into songs fixed by slot, waiting by singer, and filler."""
        fixed: dict[int, dict[str, Any]] = {}
        waiting: dict[str, list[dict[str, Any]]] = {}
        filler: list[dict[str, Any]] = []
        # A song about to restart is still the current one: up next is behind it.
        up_next = 1 if self.queue and self.queue[0] is self._recued_song else 0
        for index, item in enumerate(self.queue):
            singer = item["user"].lower()
            # The song up next stays put, so nobody is bumped while getting ready,
            # and so does every song the host placed by hand.
            if index <= up_next or item["pinned"]:
                fixed[index] = item
            elif singer in PLACEHOLDER_SINGERS:
                filler.append(item)
            else:
                waiting.setdefault(singer, []).append(item)
        return fixed, waiting, filler

    def enqueue(
        self,
        song_path: str,
        user: str = "Pikaraoke",
        semitones: int = 0,
        add_to_front: bool = False,
        log_action: bool = True,
    ) -> list[bool | str]:
        """Add a song to the queue. Returns [success, message].

        add_to_front is for restarting the song on screen, not for jumping the queue.
        """
        title = self._resolve_title(song_path)

        if self.is_song_in_queue(song_path):
            logging.warning("Song is already in queue, will not add: " + song_path)
            return [
                False,
                _("Song is already in the queue: %s") % title,
            ]

        if self.is_user_limited(user):
            limit = self._preferences.get_or_default("limit_user_songs_by")
            logging.debug("User limited by: " + str(limit))
            return [
                False,
                _("You reached the limit of %s song(s) from an user in queue!") % (str(limit)),
            ]

        queue_item = {
            "user": user,
            "file": song_path,
            "title": title,
            "semitones": semitones,
            "pinned": False,
        }
        if add_to_front:
            # MSG: Message shown after the song is added to the top of the queue
            self._events.emit(
                "notification",
                _("%s added to top of queue: %s") % (user, queue_item["title"]),
                "info",
            )
            self._recued_song = queue_item
            self.queue.insert(0, queue_item)
        else:
            if log_action:
                # MSG: Message shown after the song is added to the queue
                self._events.emit(
                    "notification",
                    _("%s added to the queue: %s") % (user, queue_item["title"]),
                    "info",
                )
            self.queue.append(queue_item)
            self.rebalance()
        self._announce_change()
        # Last, so the duration probe a subscriber runs does not sit in front of
        # the UI updates. The song waits minutes before it plays.
        self._events.emit("song_queued", song_path)
        return [
            True,
            _("Song added to the queue: %s") % title,
        ]

    def update_song_path(self, old_path: str, new_path: str, new_title: str) -> bool:
        """Point a queue entry at a renamed file, keeping position, user and key.

        Returns False if the song was not queued. Emits nothing: the caller
        renames the library too and announces both changes at once.
        """
        index = self._find_song_index(old_path)
        if index == -1:
            return False
        if self.is_song_in_queue(new_path):
            logging.error("Renamed song is already in the queue: " + new_path)
            return False
        self.queue[index]["file"] = new_path
        self.queue[index]["title"] = new_title
        return True

    def has_user(self, name: str) -> bool:
        """Whether any queued item was added under this name (case-insensitively)."""
        singer = name.lower()
        return any(item["user"].lower() == singer for item in self.queue)

    def rename_singer(self, old_name: str, new_name: str) -> int:
        """Re-attribute every queued item from old_name to new_name, and count them.

        Matched case-insensitively, as the cap and smart queue match names. Emits
        nothing and leaves the order alone: the caller moves the singer row and
        the song on screen too, then rebalances and announces it all at once.
        """
        old = old_name.lower()
        moved = 0
        for item in self.queue:
            if item["user"].lower() == old:
                item["user"] = new_name
                moved += 1
        return moved

    def queue_add_random(self, amount: int) -> bool:
        """Add random songs to the queue. Returns False if ran out of songs."""
        logging.info("Adding %d random songs to queue" % amount)

        if not self._get_available_songs:
            logging.error("No available songs callback provided!")
            return False

        available_songs = self._get_available_songs()

        if not available_songs:
            logging.warning("No available songs!")
            return False

        # Get songs not already in queue
        queued_paths = {item["file"] for item in self.queue}
        eligible_songs = [s for s in available_songs if s not in queued_paths]

        if not eligible_songs:
            logging.warning("All songs are already in queue!")
            return False

        # Sample up to 'amount' songs (or all eligible if fewer available)
        sample_size = min(amount, len(eligible_songs))
        selected = random.sample(eligible_songs, sample_size)

        for song in selected:
            self.enqueue(song, "Randomizer")

        if sample_size < amount:
            logging.warning("Ran out of songs! Only added %d" % sample_size)
            return False

        return True

    def queue_clear(self) -> None:
        """Clear all songs from the queue and skip current song."""
        # MSG: Message shown after the queue is cleared
        self._events.emit("notification", _("Clear queue"), "danger")
        self.queue = []
        self._announce_change()
        self._events.emit("skip_requested")

    def reorder(self, old_index: int, new_index: int) -> bool:
        """Move a song from old_index to new_index. Returns False if indices are invalid.

        Every move the host makes comes through here, so this is where the song is
        pinned: otherwise the smart queue would undo the move at its next rebalance.
        """
        if not (0 <= old_index < len(self.queue) and 0 <= new_index < len(self.queue)):
            logging.error(
                f"Invalid reorder indices: old={old_index}, new={new_index}, queue_len={len(self.queue)}"
            )
            return False

        if old_index == new_index:
            return True

        item = self.queue.pop(old_index)
        self.queue.insert(new_index, item)
        if self._smart_queue_is_on():
            item["pinned"] = True
        logging.info(f"Reordered queue: moved index {old_index} to {new_index}")
        self._announce_change()
        return True

    def move_to_index(self, song_path: str, new_index: int) -> bool:
        """Move a song to an index. Returns False if not found or the index is invalid."""
        index = self._find_song_index(song_path)
        if index == -1:
            logging.error("Song not found in queue: " + song_path)
            return False
        return self.reorder(index, new_index)

    def move_to_top(self, song_path: str) -> bool:
        """Move a song to the top of the queue (index 0). Returns False if not found or already at top."""
        index = self._find_song_index(song_path)
        if index < 1:  # Not found (-1) or already at top (0)
            if index == -1:
                logging.error("Song not found in queue: " + song_path)
            else:
                logging.warning("Song is already at top of queue: " + song_path)
            return False
        return self.reorder(index, 0)

    def move_to_bottom(self, song_path: str) -> bool:
        """Move a song to the bottom of the queue. Returns False if not found or already at bottom."""
        index = self._find_song_index(song_path)
        if index < 0:
            logging.error("Song not found in queue: " + song_path)
            return False
        if index >= len(self.queue) - 1:
            logging.warning("Song is already at bottom of queue: " + song_path)
            return False
        return self.reorder(index, len(self.queue) - 1)

    def pop_next(self) -> dict[str, Any] | None:
        """Remove and return the next song from the queue.

        Does not emit queue_update to avoid UI flicker during song transitions.
        The playback system emits now_playing events which trigger queue UI updates.

        Returns None if queue is empty.
        """
        if not self.queue:
            return None

        song = self.queue.pop(0)
        logging.info(f"Popped song from queue: {song['title']}")
        return song

    def get_song_user(self, song_path: str) -> str | None:
        """The singer a queued song belongs to, or None when it is not queued."""
        index = self._find_song_index(song_path)
        return self.queue[index]["user"] if index != -1 else None

    def set_song_semitones(self, song_path: str, semitones: int) -> bool:
        """Set the key a queued song will transcode in when it starts.

        Pre-sets pitch while a song waits, so it transcodes once in the chosen
        key. Returns False if the song is not in the queue.
        """
        index = self._find_song_index(song_path)
        if index == -1:
            logging.error("Song not found in queue: " + song_path)
            return False
        self.queue[index]["semitones"] = semitones
        self._events.emit("now_playing_update")
        return True

    def queue_edit(self, song_path: str, action: str) -> bool:
        """Change one queued song. Action: 'up', 'down', 'unpin' or 'delete'."""
        index = self._find_song_index(song_path)
        if index == -1:
            logging.error("Song not found in queue: " + song_path)
            return False

        if action == "up":
            if index < 1:
                logging.warning("Song is up next, can't bump up in queue: " + song_path)
                return False
            return self.reorder(index, index - 1)

        if action == "down":
            if index == len(self.queue) - 1:
                logging.warning("Song is already last, can't bump down in queue: " + song_path)
                return False
            return self.reorder(index, index + 1)

        if action == "unpin":
            self.queue[index]["pinned"] = False
            self.rebalance()
            logging.info("Unpinned song in queue: " + song_path)
            self._announce_change()
            return True

        if action == "delete":
            # Before logging, which can yield and leave the index pointing elsewhere.
            del self.queue[index]
            logging.info("Deleted song from queue: " + song_path)
            self.rebalance()
            self._announce_change()
            return True

        logging.error("Unrecognized action: " + action)
        return False
