// Unit tests for the playback confirmations in spa-navigation.js. They load
// the served script against the confirm dialog's markup and stub only the
// network, so they see what the host sees: whether the dialog is open, and
// whether a request went out.

import { createRequire } from "node:module";
import $ from "jquery";
import { beforeAll, beforeEach, describe, expect, it } from "vitest";

// The confirm dialog, mirroring base.html.
const CONFIRM_MODAL = `
  <div class="modal" id="confirm-modal">
    <div class="modal-background"></div>
    <div class="modal-card is-prose">
      <header class="modal-card-head">
        <p class="modal-card-title" id="confirm-title"></p>
        <button class="delete confirm-cancel" aria-label="close"></button>
      </header>
      <section class="modal-card-body">
        <p id="confirm-message" class="is-hidden"></p>
        <p id="confirm-warning" class="is-hidden">
          <span class="icon"><i class="ph ph-warning" aria-hidden="true"></i></span>
          <span id="confirm-warning-text"></span>
        </p>
      </section>
      <footer class="modal-card-foot">
        <button class="button confirm-cancel">Cancel</button>
        <button class="button" id="confirm-ok">
          <span class="icon is-hidden" id="confirm-ok-icon"><i class="ph" aria-hidden="true"></i></span>
          <span id="confirm-ok-text"></span>
        </button>
      </footer>
    </div>
  </div>
`;

const ACTIONS = [
  {
    helper: "confirmSkip",
    request: "POST /karaoke/api/skip playback_id=song-a",
    title: "Skip track",
    message: "Skip this track? If you didn't add this song, ask permission first.",
    label: "Skip",
    icon: "ph-skip-forward",
  },
  {
    helper: "confirmRestart",
    request: "POST /karaoke/api/restart playback_id=song-a",
    title: "Restart track",
    message: "Are you sure you want to restart this track?",
    label: "Restart",
    icon: "ph-arrow-counter-clockwise",
  },
];

const WAYS_TO_CANCEL = [
  ["the Cancel button", () => click("footer .confirm-cancel")],
  ["the close button", () => click("header .confirm-cancel")],
  ["a background click", () => click(".modal-background")],
  [
    "Escape",
    () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })),
  ],
];

let requests = [];
let nowPlayingListeners = [];

// The server announcing which playback is loaded; null once a song has ended.
const announce = (playbackId) =>
  [...nowPlayingListeners].forEach((listener) => listener({ playback_id: playbackId }));

const modal = () => document.getElementById("confirm-modal");
const isOpen = () => modal().classList.contains("is-active");
const click = (selector) => modal().querySelector(selector).click();
const text = (id) => document.getElementById(id).textContent;

beforeAll(() => {
  window.jQuery = $;
  window.$ = $;
  $.ajax = ({ type, url, data }) => {
    requests.push(`${type.toUpperCase()} ${url} ${$.param(data)}`);
    return $.Deferred().resolve();
  };
  window.socket = {
    on: (_event, listener) => nowPlayingListeners.push(listener),
    off: (_event, listener) => {
      nowPlayingListeners = nowPlayingListeners.filter((other) => other !== listener);
    },
  };
  window.pikaraokeConfig = { basePath: "/karaoke" };
  // base.html's strings, in English.
  window.translations = {
    skipTitle: "Skip track",
    confirmSkipTrack: "Skip this track? If you didn't add this song, ask permission first.",
    skipAction: "Skip",
    restartTitle: "Restart track",
    confirmRestartTrack: "Are you sure you want to restart this track?",
    restartAction: "Restart",
  };
  // Through Node's CJS loader, so the V8 coverage provider can attribute the
  // executed lines to the file on disk.
  createRequire(import.meta.url)("../../pikaraoke/static/spa-navigation.js");
});

beforeEach(() => {
  // A test that leaves the dialog open leaves its Escape listener behind.
  $(document).off("keydown.confirm");
  document.body.innerHTML = CONFIRM_MODAL;
  requests = [];
  nowPlayingListeners = [];
});

describe.each(ACTIONS)("$helper", ({ helper, request, title, message, label, icon }) => {
  it("opens the dialog without sending anything", () => {
    window[helper]("song-a");

    expect(isOpen()).toBe(true);
    expect(text("confirm-title")).toBe(title);
    expect(text("confirm-message")).toBe(message);
    expect(text("confirm-ok-text")).toBe(label);
    expect(document.querySelector("#confirm-ok-icon i").classList.contains(icon)).toBe(true);
    expect(requests).toEqual([]);
  });

  it("sends one request and closes the dialog when confirmed", () => {
    window[helper]("song-a");
    click("#confirm-ok");

    expect(requests).toEqual([request]);
    expect(isOpen()).toBe(false);
  });

  it.each(WAYS_TO_CANCEL)("closes the dialog and sends nothing on %s", (_name, cancel) => {
    window[helper]("song-a");
    cancel();

    expect(isOpen()).toBe(false);
    expect(requests).toEqual([]);
  });

  it.each(WAYS_TO_CANCEL)("sends one request when confirmed after %s", (_name, cancel) => {
    window[helper]("song-a");
    cancel();
    window[helper]("song-a");
    click("#confirm-ok");

    expect(requests).toEqual([request]);
  });

  it.each([
    ["the next song loads", "song-b"],
    ["the song ends", null],
  ])("closes the dialog and sends nothing when %s", (_name, playbackId) => {
    window[helper]("song-a");
    announce(playbackId);

    expect(isOpen()).toBe(false);
    click("#confirm-ok");
    expect(requests).toEqual([]);
  });

  it("stays open through updates about the same song", () => {
    window[helper]("song-a");
    announce("song-a");

    expect(isOpen()).toBe(true);
    click("#confirm-ok");
    expect(requests).toEqual([request]);
  });

  it("stops listening for song changes once answered", () => {
    window[helper]("song-a");
    click("#confirm-ok");

    expect(nowPlayingListeners).toEqual([]);
  });
});
