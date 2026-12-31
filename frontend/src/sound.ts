// A short sound for each move, made with Web Audio: no files to load.

import { Chess } from "chess.js";
import { captured } from "./game/captures";

export type Sound = "move" | "capture" | "check" | "checkmate";

/** The sound of a move, from the positions around it. A move that is several of these gets the
 * most important: checkmate, then check, then capture. */
export function soundFor(fenBefore: string, fenAfter: string): Sound {
  const after = new Chess(fenAfter);
  if (after.isCheckmate()) return "checkmate";
  if (after.inCheck()) return "check";
  return captured({ fen_before: fenBefore, fen_after: fenAfter }) ? "capture" : "move";
}

interface Tone {
  at: number; // seconds from the start of the sound
  hz: number;
  to?: number; // slides to this pitch
  length: number;
  volume: number;
  wave: OscillatorType;
}

const TONES: Record<Sound, Tone[]> = {
  // A light wooden tap: higher, shorter and quieter than a capture, as it is heard most.
  move: [
    { at: 0, hz: 520, to: 210, length: 0.07, volume: 0.3, wave: "triangle" },
    { at: 0, hz: 1900, to: 900, length: 0.015, volume: 0.05, wave: "square" },
  ],
  // A knock: a click on a low thump.
  capture: [
    { at: 0, hz: 320, to: 90, length: 0.13, volume: 0.5, wave: "triangle" },
    { at: 0, hz: 1500, to: 500, length: 0.03, volume: 0.12, wave: "square" },
  ],
  // Two quick rising notes.
  check: [
    { at: 0, hz: 660, length: 0.12, volume: 0.3, wave: "triangle" },
    { at: 0.1, hz: 990, length: 0.22, volume: 0.3, wave: "triangle" },
  ],
  // A falling phrase, ending on a held chord.
  checkmate: [
    { at: 0, hz: 784, length: 0.18, volume: 0.25, wave: "triangle" },
    { at: 0.15, hz: 622, length: 0.18, volume: 0.25, wave: "triangle" },
    { at: 0.3, hz: 523, length: 0.8, volume: 0.2, wave: "triangle" },
    { at: 0.3, hz: 392, length: 0.8, volume: 0.2, wave: "triangle" },
    { at: 0.3, hz: 262, length: 0.8, volume: 0.2, wave: "triangle" },
  ],
};

export function schedule(audio: BaseAudioContext, sound: Sound): void {
  for (const { at, hz, to, length, volume, wave } of TONES[sound]) {
    const start = audio.currentTime + at;
    const end = start + length;
    const oscillator = audio.createOscillator();
    const gain = audio.createGain();
    oscillator.type = wave;
    oscillator.frequency.setValueAtTime(hz, start);
    if (to) oscillator.frequency.exponentialRampToValueAtTime(to, end);
    // Starting and ending at (almost) nothing: a sudden step clicks.
    gain.gain.setValueAtTime(0.0001, start);
    gain.gain.exponentialRampToValueAtTime(volume, start + 0.005);
    gain.gain.exponentialRampToValueAtTime(0.0001, end);
    oscillator.connect(gain).connect(audio.destination);
    oscillator.start(start);
    oscillator.stop(end);
  }
}

// A sound asked for while the browser is still starting its audio is played once it has, unless
// that takes longer than this: it would no longer belong to the move.
const LATE_MS = 500;

let context: AudioContext | null = null;
let waiting: { sound: Sound; since: number } | null = null;

/** Browsers keep a page silent until the player has clicked, touched it or pressed a key: call
 * this then. */
export function unlockSound(): void {
  if (typeof AudioContext === "undefined") return;
  context ??= new AudioContext();
  if (context.state !== "running") void context.resume().then(playWaiting, () => {});
}

function playWaiting(): void {
  if (waiting && performance.now() - waiting.since < LATE_MS) playSound(waiting.sound);
  waiting = null;
}

export function playSound(sound: Sound): void {
  if (context?.state === "running") schedule(context, sound);
  // Not scheduled while the page is silent: such sounds would all play at once when it no longer is.
  else waiting = { sound, since: performance.now() };
}
