#!/usr/bin/env python3
"""Universal local Kokoro TTS server & optional clipboard reader for any AI.

Works without Codex by providing:
  1. A local HTTP API at http://127.0.0.1:8787 (with CORS enabled for local web apps
     like http://127.0.0.1:5173/) supporting:
       - GET  /          Minimal browser control console (type/paste text, Speak, Stop, Mute)
       - GET  /health    JSON status (voice, muted, speaking, queue_size)
       - POST /speak     JSON {"text": "..."} or plain text body -> queued & spoken live
       - POST /stop      Interrupt current playback and clear queued items
       - POST /mute      JSON {"muted": true|false} (or omit to toggle) -> updates tts_enabled.txt
  2. Optional Windows clipboard watcher (--clipboard) so copying any AI reply reads it aloud.
  3. One-shot speech (--say "Hello, sir.").

Zero extra Python packages required beyond what setup_windows.ps1 already installed.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import queue
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from codex_voice import (
    DEFAULT_LANG,
    DEFAULT_SPEED,
    DEFAULT_TOGGLE_FILE,
    DEFAULT_VOICE,
    KokoroSpeaker,
    clean_text_for_speech,
    ensure_toggle_file,
    is_tts_enabled,
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787
MAX_BODY_BYTES = 1_000_000

_CONTROL_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>JARVIS Voice Console</title>
  <style>
    :root { color-scheme: dark; font-family: system-ui, -apple-system, Segoe UI, sans-serif; }
    body { margin: 0; background: #0a0f18; color: #e6eefb; display: flex; min-height: 100vh; align-items: center; justify-content: center; padding: 24px; box-sizing: border-box; }
    .card { width: 100%; max-width: 640px; background: #111927; border: 1px solid #22324d; border-radius: 14px; padding: 22px; box-shadow: 0 20px 50px rgba(0,0,0,.45); }
    h1 { margin: 0 0 6px; font-size: 20px; letter-spacing: .04em; color: #7dd3fc; }
    .sub { margin: 0 0 16px; font-size: 13px; color: #94a3b8; }
    .status { display: flex; gap: 10px; align-items: center; margin-bottom: 14px; font-size: 13px; }
    .pill { padding: 4px 10px; border-radius: 999px; background: #1e293b; border: 1px solid #334155; }
    .pill.on { border-color: #22c55e; color: #86efac; }
    .pill.off { border-color: #ef4444; color: #fca5a5; }
    textarea { width: 100%; min-height: 140px; box-sizing: border-box; background: #0b1220; color: #f1f5f9; border: 1px solid #334155; border-radius: 10px; padding: 12px; font-size: 14px; resize: vertical; }
    .row { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 12px; }
    button { cursor: pointer; border: 1px solid #334155; border-radius: 9px; padding: 9px 16px; font-weight: 600; font-size: 14px; background: #1e293b; color: #f8fafc; }
    button.primary { background: #0284c7; border-color: #38bdf8; }
    button.danger { background: #7f1d1d; border-color: #ef4444; }
    button:hover { filter: brightness(1.1); }
    .msg { margin-top: 10px; font-size: 12px; color: #94a3b8; min-height: 18px; }
    code { color: #7dd3fc; }
  </style>
</head>
<body>
  <div class="card">
    <h1>JARVIS VOICE CONSOLE</h1>
    <p class="sub">Local Kokoro TTS (<code>bm_george</code>) &mdash; works with any AI via <code>POST /speak</code> or clipboard mode.</p>
    <div class="status">
      <span id="mutePill" class="pill">Checking...</span>
      <span id="speakPill" class="pill">Idle</span>
      <span id="queuePill" class="pill">Queue: 0</span>
    </div>
    <textarea id="text" placeholder="Paste any AI reply here (markdown, code, URLs, and diffs are stripped automatically)..."></textarea>
    <div class="row">
      <button class="primary" onclick="speak()">Speak</button>
      <button class="danger" onclick="stopSpeech()">Stop</button>
      <button id="muteBtn" onclick="toggleMute()">Toggle Mute</button>
    </div>
    <div id="msg" class="msg"></div>
  </div>
  <script>
    async function refresh() {
      try {
        const r = await fetch('/health');
        const d = await r.json();
        const mp = document.getElementById('mutePill');
        mp.textContent = d.muted ? 'Muted' : 'Voice ON';
        mp.className = 'pill ' + (d.muted ? 'off' : 'on');
        document.getElementById('muteBtn').textContent = d.muted ? 'Unmute' : 'Mute';
        document.getElementById('speakPill').textContent = d.speaking ? 'Speaking...' : 'Idle';
        document.getElementById('queuePill').textContent = 'Queue: ' + d.queue_size;
      } catch (e) {
        document.getElementById('msg').textContent = 'Server offline';
      }
    }
    async function speak() {
      const text = document.getElementById('text').value.trim();
      if (!text) return;
      const r = await fetch('/speak', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text })
      });
      const d = await r.json();
      document.getElementById('msg').textContent = d.queued ? 'Queued for speech.' : (d.reason || 'Nothing spoken.');
      refresh();
    }
    async function stopSpeech() {
      await fetch('/stop', { method: 'POST' });
      document.getElementById('msg').textContent = 'Stopped.';
      refresh();
    }
    async function toggleMute() {
      await fetch('/mute', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      refresh();
    }
    refresh();
    setInterval(refresh, 1200);
  </script>
</body>
</html>
"""


def set_tts_enabled(toggle_file: Path, enabled: bool) -> None:
    toggle_file.parent.mkdir(parents=True, exist_ok=True)
    toggle_file.write_text("on\n" if enabled else "off\n", encoding="utf-8")


def get_windows_clipboard_text() -> str | None:
    """Read Unicode text from the Windows clipboard using stdlib ctypes only."""
    if os.name != "nt":
        return None

    cf_unicodetext = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_int
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.restype = ctypes.c_int
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int

    if not user32.OpenClipboard(None):
        return None
    try:
        handle = user32.GetClipboardData(cf_unicodetext)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


class VoiceQueue:
    """Single-worker playback queue wrapping KokoroSpeaker (or dry-run printer)."""

    def __init__(
        self,
        toggle_file: Path,
        voice: str,
        speaker: KokoroSpeaker | None = None,
        dry_run: bool = False,
    ) -> None:
        self.toggle_file = toggle_file
        self.voice = voice
        self.speaker = speaker
        self.dry_run = dry_run
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._cancel_event = threading.Event()
        self._speaking = False
        self._lock = threading.Lock()
        self._shutdown = threading.Event()
        self._worker = threading.Thread(target=self._run, name="kokoro-worker", daemon=True)
        self._worker.start()

    def enqueue(self, raw_text: str, clean: bool = True) -> dict[str, Any]:
        cleaned = clean_text_for_speech(raw_text) if clean else raw_text.strip()
        if not cleaned:
            return {"queued": False, "reason": "empty after cleaning", "chars": 0}
        if not is_tts_enabled(self.toggle_file):
            return {"queued": False, "reason": "muted via tts_enabled.txt", "chars": len(cleaned)}
        self._queue.put(cleaned)
        return {"queued": True, "chars": len(cleaned), "queue_size": self._queue.qsize()}

    def stop(self) -> None:
        self._cancel_event.set()
        while True:
            try:
                item = self._queue.get_nowait()
                if item is None:
                    self._queue.put(None)
                    break
                self._queue.task_done()
            except queue.Empty:
                break
        if self.speaker is not None:
            self.speaker.stop()

    def status(self) -> dict[str, Any]:
        with self._lock:
            speaking = self._speaking
        return {
            "status": "ok",
            "voice": self.voice,
            "muted": not is_tts_enabled(self.toggle_file),
            "speaking": speaking,
            "queue_size": self._queue.qsize(),
            "dry_run": self.dry_run,
        }

    def close(self) -> None:
        self._shutdown.set()
        self.stop()
        self._queue.put(None)
        self._worker.join(timeout=2.0)

    def _run(self) -> None:
        while not self._shutdown.is_set():
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                return

            self._cancel_event.clear()
            with self._lock:
                self._speaking = True
            try:
                preview = item if len(item) <= 120 else item[:117] + "..."
                print(f"[JARVIS] Speaking: {preview}", flush=True)
                if self.dry_run or self.speaker is None:
                    print(f"[DRY-RUN] {item}", flush=True)
                else:
                    self.speaker.speak(item, cancel_event=self._cancel_event)
            except Exception as exc:
                print(f"[JARVIS] Playback error: {exc}", flush=True)
            finally:
                with self._lock:
                    self._speaking = False
                self._queue.task_done()


def clipboard_watcher(voice_queue: VoiceQueue, stop_event: threading.Event, interval: float = 0.5) -> None:
    """Watch the Windows clipboard for newly copied text and speak it."""
    if os.name != "nt":
        print("[JARVIS] Clipboard watcher is Windows-only; skipping on this OS.", flush=True)
        return

    print("[JARVIS] Clipboard watcher ON — copy any AI reply to hear it aloud.", flush=True)
    last_hash = ""
    initial = get_windows_clipboard_text()
    if initial:
        last_hash = hashlib.sha1(initial.encode("utf-8", errors="ignore")).hexdigest()

    while not stop_event.is_set():
        text = get_windows_clipboard_text()
        if text and text.strip():
            digest = hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()
            if digest != last_hash:
                last_hash = digest
                result = voice_queue.enqueue(text)
                if result.get("queued"):
                    print(f"[JARVIS] Queued copied text ({result['chars']} chars).", flush=True)
        stop_event.wait(interval)


def make_handler(voice_queue: VoiceQueue, toggle_file: Path) -> type[BaseHTTPRequestHandler]:
    class VoiceHTTPHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_body(self) -> bytes:
            length_raw = self.headers.get("Content-Length", "0")
            try:
                length = int(length_raw)
            except ValueError:
                length = 0
            if length <= 0:
                return b""
            if length > MAX_BODY_BYTES:
                raise ValueError("Payload too large")
            return self.rfile.read(length)

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self._send_cors()
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                body = _CONTROL_HTML.encode("utf-8")
                self.send_response(200)
                self._send_cors()
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/health":
                self._send_json(200, voice_queue.status())
                return
            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            try:
                raw = self._read_body()
            except ValueError as exc:
                self._send_json(413, {"error": str(exc)})
                return

            if path == "/speak":
                text = ""
                clean = True
                if raw:
                    decoded = raw.decode("utf-8", errors="replace").strip()
                    ctype = (self.headers.get("Content-Type") or "").lower()
                    if "application/json" in ctype or decoded.startswith("{"):
                        try:
                            data = json.loads(decoded)
                        except json.JSONDecodeError:
                            self._send_json(400, {"error": "Invalid JSON body"})
                            return
                        if isinstance(data, dict):
                            val = data.get("text", "")
                            text = val if isinstance(val, str) else str(val)
                            if "clean" in data:
                                clean = bool(data["clean"])
                    else:
                        text = decoded
                result = voice_queue.enqueue(text, clean=clean)
                self._send_json(200, result)
                return

            if path == "/stop":
                voice_queue.stop()
                self._send_json(200, {"stopped": True, **voice_queue.status()})
                return

            if path == "/mute":
                currently_enabled = is_tts_enabled(toggle_file)
                new_muted = currently_enabled  # default: toggle
                if raw:
                    try:
                        data = json.loads(raw.decode("utf-8", errors="replace"))
                        if isinstance(data, dict) and "muted" in data:
                            new_muted = bool(data["muted"])
                    except json.JSONDecodeError:
                        self._send_json(400, {"error": "Invalid JSON body"})
                        return
                set_tts_enabled(toggle_file, not new_muted)
                if new_muted:
                    voice_queue.stop()
                self._send_json(200, voice_queue.status())
                return

            self._send_json(404, {"error": "Not found"})

    return VoiceHTTPHandler


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Universal Kokoro TTS (bm_george) HTTP server and optional clipboard reader."
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Bind port (default: 8787)")
    parser.add_argument("--lang", default=DEFAULT_LANG, help="Kokoro language code (default: b)")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help="Kokoro voice ID (default: bm_george)")
    parser.add_argument("--speed", type=float, default=DEFAULT_SPEED, help="Speech speed multiplier (default: 1.0)")
    parser.add_argument(
        "--toggle-file",
        type=Path,
        default=DEFAULT_TOGGLE_FILE,
        help="Mute toggle file containing 'on' or 'off' (default: C:\\kokoro\\tts_enabled.txt)",
    )
    parser.add_argument(
        "--clipboard",
        action="store_true",
        help="Also watch the Windows clipboard and speak newly copied text",
    )
    parser.add_argument(
        "--say",
        default=None,
        help="Speak one message and exit",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run without loading Kokoro or playing audio (prints what would be spoken)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    ensure_toggle_file(args.toggle_file)

    speaker: KokoroSpeaker | None = None
    if not args.dry_run:
        speaker = KokoroSpeaker(
            lang_code=args.lang,
            voice=args.voice,
            speed=args.speed,
            toggle_file=args.toggle_file,
        )

    if args.say is not None:
        cleaned = clean_text_for_speech(args.say)
        if args.dry_run or speaker is None:
            print(f"[DRY-RUN] {cleaned}", flush=True)
        else:
            speaker.speak(cleaned, force=True)
        return 0

    voice_queue = VoiceQueue(
        toggle_file=args.toggle_file,
        voice=args.voice,
        speaker=speaker,
        dry_run=args.dry_run,
    )
    stop_event = threading.Event()
    clip_thread: threading.Thread | None = None
    if args.clipboard:
        clip_thread = threading.Thread(
            target=clipboard_watcher,
            args=(voice_queue, stop_event),
            name="clipboard-watcher",
            daemon=True,
        )
        clip_thread.start()

    server = ThreadingHTTPServer((args.host, args.port), make_handler(voice_queue, args.toggle_file))
    print(f"[JARVIS] Voice Console: http://{args.host}:{args.port}/", flush=True)
    print(f"[JARVIS] HTTP API:      POST http://{args.host}:{args.port}/speak  {{\"text\": \"...\"}}", flush=True)
    print(f"[JARVIS] Mute toggle:   {args.toggle_file}", flush=True)
    print("[JARVIS] Ready. Press Ctrl+C to quit.", flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[JARVIS] Shutting down. Goodbye, sir.", flush=True)
    finally:
        stop_event.set()
        server.server_close()
        voice_queue.close()
        if clip_thread is not None:
            clip_thread.join(timeout=1.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
