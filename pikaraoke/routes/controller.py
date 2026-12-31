"""Playback control routes for skip, pause, volume, and transpose."""

from flask import jsonify
from flask_smorest import Blueprint
from marshmallow import Schema, fields

from pikaraoke.lib.auth import public, refuse
from pikaraoke.lib.current_app import (
    broadcast_event,
    get_karaoke_instance,
    is_song_owner,
)

controller_bp = Blueprint("controller", __name__)


class PlaybackForm(Schema):
    playback_id = fields.String(
        load_default=None,
        metadata={
            "description": "Playback to act on; ignored if it is no longer the one playing. "
            "Omit to act on whatever is current"
        },
    )


def _is_stale(k, playback_id: str | None) -> bool:
    """Whether a request names a playback that is not the one playing.

    The song can change between the caller choosing an action and it arriving,
    and the action must not land on the next singer's song instead.
    """
    playback = k.playback_controller
    return playback_id is not None and not (
        playback.is_playing and playback.playback_id == playback_id
    )


def _cued_song_user(k) -> str | None:
    """The singer of the song cued to start, or None when the queue is empty."""
    queue = k.queue_manager.queue
    return queue[0]["user"] if queue else None


@controller_bp.route("/api/skip", methods=["POST"])
@controller_bp.arguments(PlaybackForm, location="form")
def skip(form):
    """Skip the playing song, or drop the song cued to start when autoplay is off.

    Admin-only: ending a turn is a call about the running order, not one song.
    """
    k = get_karaoke_instance()
    if _is_stale(k, form["playback_id"]):
        return jsonify({"success": False})
    # Fade the splash video only when one is playing; a cued song has no player to stop.
    if k.playback_controller.is_playing:
        broadcast_event("skip", "user command")
    k.skip()
    return jsonify({"success": True})


@controller_bp.route("/api/pause", methods=["POST"])
@public
def pause():
    """Toggle pause/resume playback, for the playing song's own singer or the admin."""
    k = get_karaoke_instance()
    if not is_song_owner(k.playback_controller.now_playing_user):
        return refuse()
    if k.playback_controller.is_paused:
        broadcast_event("play")
    else:
        broadcast_event("pause")
    k.playback_controller.pause()
    return jsonify({"success": True})


@controller_bp.route("/api/play", methods=["POST"])
@public
def play():
    """Start the song waiting on the splash, for its own singer or the admin.

    No socket broadcast: the run loop pops the song and the now_playing update
    carries the player into playback.
    """
    k = get_karaoke_instance()
    if not is_song_owner(_cued_song_user(k)):
        return refuse()
    k.playback_controller.request_start()
    return jsonify({"success": True})


@controller_bp.route("/api/transpose/<semitones>", methods=["POST"])
@public
def transpose(semitones):
    """Transpose (pitch shift) the current song, for its own singer or the admin."""
    k = get_karaoke_instance()
    if not is_song_owner(k.playback_controller.now_playing_user):
        return refuse()
    broadcast_event("skip", "transpose current")
    k.transpose_current(int(semitones))
    return jsonify({"success": True})


@controller_bp.route("/api/restart", methods=["POST"])
@public
@controller_bp.arguments(PlaybackForm, location="form")
def restart(form):
    """Restart the current song, for its own singer or the admin."""
    k = get_karaoke_instance()
    if _is_stale(k, form["playback_id"]):
        return jsonify({"success": False})
    if not is_song_owner(k.playback_controller.now_playing_user):
        return refuse()
    # Autoplay off re-cues to the waiting state (a skip-like stop); on replays in place.
    if k.preferences.get_or_default("autoplay"):
        broadcast_event("restart")
    else:
        broadcast_event("skip", "restart")
    k.restart()
    return jsonify({"success": True})


@controller_bp.route("/api/volume/<volume>", methods=["POST"])
def volume(volume):
    """Set the playback volume."""
    k = get_karaoke_instance()
    broadcast_event("volume", volume)
    k.volume_change(float(volume))
    return jsonify({"success": True})


@controller_bp.route("/api/vol_up", methods=["POST"])
def vol_up():
    """Increase volume by 10%."""
    k = get_karaoke_instance()
    broadcast_event("volume", "up")
    k.vol_up()
    return jsonify({"success": True})


@controller_bp.route("/api/vol_down", methods=["POST"])
def vol_down():
    """Decrease volume by 10%."""
    k = get_karaoke_instance()
    broadcast_event("volume", "down")
    k.vol_down()
    return jsonify({"success": True})
