#!/usr/bin/env python3
"""Local J.A.R.V.I.S. Voice Assistant & Kokoro TTS Server (bm_george).

Gives you real two-way voice conversation with zero extra pip installs:
  1. Open http://127.0.0.1:8787/ in Chrome or Edge on Windows.
  2. Click the microphone button and speak (free browser Web Speech API).
  3. Sends your words to local Ollama (free, unlimited, default http://127.0.0.1:11434/v1)
     or any OpenAI-compatible API configured in C:\\kokoro\\.env.
  4. Speaks the reply right back using Kokoro TTS (bm_george) via live sounddevice output.

HTTP API (CORS enabled for local web apps like http://127.0.0.1:5173/):
  - GET  /          JARVIS Voice Assistant web console (talk, chat, speak, stop, mute)
  - GET  /health    JSON status (voice, muted, speaking, queue_size, ai)
  - POST /chat      JSON {"message": "...", "speak": true} -> AI reply + Kokoro playback
  - POST /reset     Clear conversation history
  - POST /speak     JSON {"text": "..."} or plain text -> speak directly via Kokoro
  - POST /stop      Interrupt current playback and clear queue
  - POST /mute      JSON {"muted": true|false} (or omit to toggle) -> updates tts_enabled.txt

Also supports:
  - --clipboard     Watch Windows clipboard and speak newly copied text
  - --say "..."     Speak one phrase and exit
  - --dry-run       Run without loading Kokoro or playing audio
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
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
DEFAULT_AI_PROVIDER = "ollama"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434/v1"
DEFAULT_OLLAMA_MODEL = "qwen2.5:7b"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_SYSTEM_PROMPT = (
    "You are J.A.R.V.I.S., a calm, sharp, helpful British AI assistant. "
    "Occasionally address the user as 'sir' naturally, without overdoing it. "
    "Your replies will be read aloud, so respond in concise, natural spoken English "
    "(usually 1 to 3 sentences) without markdown formatting, URLs, or large code blocks "
    "unless the user explicitly asks for them."
)
MAX_BODY_BYTES = 1_000_000
MAX_HISTORY_MESSAGES = 20

_CONTROL_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>J.A.R.V.I.S. Voice Assistant</title>
  <style>
    :root { color-scheme: dark; font-family: system-ui, -apple-system, Segoe UI, sans-serif; }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      background: radial-gradient(circle at top, #0f2038 0%, #070b12 58%, #04070c 100%);
      color: #e6eefb;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 20px;
    }
    .app {
      width: 100%;
      max-width: 720px;
      background: rgba(13, 21, 34, 0.92);
      border: 1px solid #1e3a5f;
      border-radius: 18px;
      padding: 22px;
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.55);
    }
    .header {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      margin-bottom: 14px;
    }
    h1 { margin: 0; font-size: 20px; letter-spacing: 0.14em; color: #7dd3fc; }
    .sub { margin: 2px 0 0; font-size: 12px; color: #94a3b8; }
    .pills { display: flex; flex-wrap: wrap; gap: 8px; font-size: 12px; }
    .pill {
      padding: 4px 10px;
      border-radius: 999px;
      background: #132033;
      border: 1px solid #2b4162;
      color: #cbd5e1;
    }
    .pill.ok { border-color: #22c55e; color: #86efac; }
    .pill.warn { border-color: #f59e0b; color: #fcd34d; }
    .pill.err { border-color: #ef4444; color: #fca5a5; }
    .pill.active { border-color: #38bdf8; color: #7dd3fc; }

    .orb-zone {
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: 18px 10px 14px;
      gap: 12px;
    }
    .orb {
      width: 124px;
      height: 124px;
      border-radius: 50%;
      border: 3px solid #38bdf8;
      background: radial-gradient(circle, rgba(56,189,248,0.28) 0%, rgba(14,116,144,0.16) 55%, rgba(7,15,28,0.95) 100%);
      color: #e0f2fe;
      font-size: 14px;
      font-weight: 700;
      letter-spacing: 0.1em;
      cursor: pointer;
      box-shadow: 0 0 28px rgba(56, 189, 248, 0.35), inset 0 0 24px rgba(56, 189, 248, 0.25);
      transition: transform 0.15s ease, box-shadow 0.2s ease, border-color 0.2s ease;
      display: flex;
      align-items: center;
      justify-content: center;
      text-align: center;
      padding: 8px;
    }
    .orb:hover { transform: scale(1.04); }
    .orb.listening {
      border-color: #22c55e;
      box-shadow: 0 0 38px rgba(34, 197, 94, 0.6), inset 0 0 28px rgba(34, 197, 94, 0.35);
      animation: pulse 1.2s ease-in-out infinite;
    }
    .orb.thinking {
      border-color: #f59e0b;
      box-shadow: 0 0 36px rgba(245, 158, 11, 0.5), inset 0 0 24px rgba(245, 158, 11, 0.3);
    }
    .orb.speaking {
      border-color: #a855f7;
      box-shadow: 0 0 38px rgba(168, 85, 247, 0.55), inset 0 0 26px rgba(168, 85, 247, 0.3);
      animation: pulse 1.5s ease-in-out infinite;
    }
    @keyframes pulse {
      0%, 100% { transform: scale(1); }
      50% { transform: scale(1.06); }
    }
    .orb-hint { font-size: 13px; color: #94a3b8; text-align: center; min-height: 18px; }
    .live-transcript {
      font-size: 13px;
      color: #7dd3fc;
      min-height: 18px;
      text-align: center;
      max-width: 90%;
    }
    .options {
      display: flex;
      flex-wrap: wrap;
      justify-content: center;
      gap: 14px;
      font-size: 13px;
      color: #cbd5e1;
      margin-bottom: 12px;
    }
    .options label { display: flex; align-items: center; gap: 6px; cursor: pointer; }

    .chat {
      background: #080f1a;
      border: 1px solid #1e2d44;
      border-radius: 12px;
      padding: 12px;
      height: 230px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 10px;
      margin-bottom: 12px;
    }
    .msg {
      padding: 9px 12px;
      border-radius: 10px;
      max-width: 88%;
      font-size: 14px;
      line-height: 1.45;
      white-space: pre-wrap;
    }
    .msg.user { align-self: flex-end; background: #0c4a6e; border: 1px solid #0284c7; }
    .msg.assistant { align-self: flex-start; background: #142033; border: 1px solid #2b4162; }
    .msg.system { align-self: center; background: #1f1720; border: 1px solid #7f1d1d; color: #fecaca; font-size: 12px; max-width: 100%; }
    .msg .who { font-size: 11px; letter-spacing: 0.08em; text-transform: uppercase; color: #93c5fd; margin-bottom: 3px; }

    .composer { display: flex; gap: 8px; flex-wrap: wrap; }
    input[type="text"] {
      flex: 1 1 260px;
      background: #0b1220;
      color: #f8fafc;
      border: 1px solid #334155;
      border-radius: 10px;
      padding: 10px 12px;
      font-size: 14px;
    }
    button.btn {
      cursor: pointer;
      border: 1px solid #334155;
      border-radius: 10px;
      padding: 9px 14px;
      font-weight: 600;
      font-size: 13px;
      background: #1e293b;
      color: #f8fafc;
    }
    button.btn.primary { background: #0284c7; border-color: #38bdf8; }
    button.btn.danger { background: #7f1d1d; border-color: #ef4444; }
    button.btn:hover { filter: brightness(1.1); }
    .toolbar { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; justify-content: space-between; align-items: center; }
    .banner {
      display: none;
      margin-bottom: 12px;
      padding: 10px 12px;
      border-radius: 10px;
      border: 1px solid #b45309;
      background: rgba(120, 53, 15, 0.25);
      color: #fde68a;
      font-size: 12px;
      line-height: 1.5;
    }
    code { color: #7dd3fc; }
  </style>
</head>
<body>
  <div class="app">
    <div class="header">
      <div>
        <h1>J.A.R.V.I.S.</h1>
        <div class="sub">Voice Assistant &bull; Kokoro <code>bm_george</code></div>
      </div>
      <div class="pills">
        <span id="aiPill" class="pill">AI: checking...</span>
        <span id="mutePill" class="pill">Voice: ...</span>
        <span id="speakPill" class="pill">Idle</span>
      </div>
    </div>

    <div id="banner" class="banner"></div>

    <div class="orb-zone">
      <button id="orb" class="orb" onclick="toggleListen()">TAP TO<br>TALK</button>
      <div id="orbHint" class="orb-hint">Click the orb and speak in Chrome or Edge.</div>
      <div id="liveText" class="live-transcript"></div>
    </div>

    <div class="options">
      <label><input type="checkbox" id="handsFree"> Hands-free conversation loop</label>
    </div>

    <div id="chat" class="chat"></div>

    <div class="composer">
      <input id="input" type="text" placeholder="Or type a question for J.A.R.V.I.S. and press Enter..." onkeydown="if(event.key==='Enter') sendText()">
      <button class="btn primary" onclick="sendText()">Ask JARVIS</button>
      <button class="btn" onclick="speakOnly()" title="Read the typed text directly without AI">Read Aloud</button>
    </div>

    <div class="toolbar">
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button class="btn danger" onclick="stopSpeech()">Stop</button>
        <button id="muteBtn" class="btn" onclick="toggleMute()">Mute</button>
        <button class="btn" onclick="clearChat()">Clear Chat</button>
      </div>
      <span id="micNote" style="font-size:12px;color:#94a3b8;"></span>
    </div>
  </div>

  <script>
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    let recognition = null;
    let listening = false;
    let thinking = false;
    let speaking = false;
    let muted = false;
    let resumeAfterSpeak = false;
    let finalTranscript = '';

    const orb = document.getElementById('orb');
    const orbHint = document.getElementById('orbHint');
    const liveText = document.getElementById('liveText');
    const chat = document.getElementById('chat');
    const banner = document.getElementById('banner');
    const handsFree = document.getElementById('handsFree');

    if (!SpeechRecognition) {
      document.getElementById('micNote').textContent = 'Mic requires Chrome or Edge';
      orbHint.textContent = 'Use Microsoft Edge or Google Chrome for microphone input, or type below.';
    } else {
      document.getElementById('micNote').textContent = 'Mic ready (browser speech recognition)';
    }

    function addMsg(role, text) {
      const el = document.createElement('div');
      el.className = 'msg ' + role;
      if (role !== 'system') {
        const who = document.createElement('div');
        who.className = 'who';
        who.textContent = role === 'user' ? 'You' : 'J.A.R.V.I.S.';
        el.appendChild(who);
      }
      const body = document.createElement('div');
      body.textContent = text;
      el.appendChild(body);
      chat.appendChild(el);
      chat.scrollTop = chat.scrollHeight;
    }

    function updateOrb() {
      orb.className = 'orb';
      if (thinking) {
        orb.classList.add('thinking');
        orb.innerHTML = 'THINKING';
        orbHint.textContent = 'Consulting AI...';
      } else if (speaking) {
        orb.classList.add('speaking');
        orb.innerHTML = 'SPEAKING';
        orbHint.textContent = 'Click Stop to interrupt.';
      } else if (listening) {
        orb.classList.add('listening');
        orb.innerHTML = 'LISTENING';
        orbHint.textContent = 'Speak now — pause briefly when done.';
      } else {
        orb.innerHTML = 'TAP TO<br>TALK';
        orbHint.textContent = SpeechRecognition
          ? 'Click the orb and ask J.A.R.V.I.S. anything.'
          : 'Type a question below (or open in Chrome/Edge for mic).';
      }
    }

    function initRecognition() {
      if (!SpeechRecognition) return null;
      const r = new SpeechRecognition();
      r.lang = 'en-US';
      r.interimResults = true;
      r.continuous = false;

      r.onstart = () => {
        listening = true;
        finalTranscript = '';
        liveText.textContent = '';
        updateOrb();
      };
      r.onresult = (event) => {
        let interim = '';
        for (let i = event.resultIndex; i < event.results.length; i++) {
          const piece = event.results[i][0].transcript;
          if (event.results[i].isFinal) {
            finalTranscript += piece + ' ';
          } else {
            interim += piece;
          }
        }
        liveText.textContent = (finalTranscript + interim).trim();
      };
      r.onerror = (event) => {
        if (event.error === 'not-allowed') {
          addMsg('system', 'Microphone access blocked. Allow microphone permission in your browser address bar.');
          handsFree.checked = false;
        } else if (event.error !== 'no-speech' && event.error !== 'aborted') {
          addMsg('system', 'Mic error: ' + event.error);
        }
        listening = false;
        updateOrb();
      };
      r.onend = () => {
        listening = false;
        const spoken = (finalTranscript || liveText.textContent).trim();
        finalTranscript = '';
        liveText.textContent = '';
        updateOrb();
        if (spoken && !thinking) {
          askJarvis(spoken);
        }
      };
      return r;
    }

    function toggleListen() {
      if (speaking) {
        stopSpeech();
        return;
      }
      if (thinking) return;
      if (!SpeechRecognition) {
        addMsg('system', 'Open http://127.0.0.1:8787/ in Microsoft Edge or Google Chrome to use the microphone.');
        return;
      }
      if (listening && recognition) {
        recognition.stop();
        return;
      }
      recognition = initRecognition();
      try {
        recognition.start();
      } catch (e) {
        addMsg('system', 'Could not start microphone: ' + e.message);
      }
    }

    async function askJarvis(message) {
      const text = message.trim();
      if (!text) return;
      addMsg('user', text);
      thinking = true;
      updateOrb();
      try {
        const res = await fetch('/chat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ message: text, speak: true })
        });
        const data = await res.json();
        if (!res.ok) {
          addMsg('system', data.error || 'AI request failed.');
          resumeAfterSpeak = false;
        } else {
          addMsg('assistant', data.reply);
          if (handsFree.checked && !muted && data.queued) {
            resumeAfterSpeak = true;
          }
        }
      } catch (e) {
        addMsg('system', 'Could not reach JARVIS backend: ' + e.message);
      } finally {
        thinking = false;
        await refresh();
        updateOrb();
      }
    }

    function sendText() {
      const el = document.getElementById('input');
      const text = el.value.trim();
      if (!text) return;
      el.value = '';
      askJarvis(text);
    }

    async function speakOnly() {
      const el = document.getElementById('input');
      const text = el.value.trim();
      if (!text) return;
      await fetch('/speak', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text })
      });
      refresh();
    }

    async function stopSpeech() {
      resumeAfterSpeak = false;
      if (listening && recognition) {
        try { recognition.abort(); } catch (e) {}
      }
      await fetch('/stop', { method: 'POST' });
      refresh();
    }

    async function toggleMute() {
      await fetch('/mute', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      refresh();
    }

    async function clearChat() {
      await fetch('/reset', { method: 'POST' });
      chat.innerHTML = '';
      addMsg('system', 'Conversation cleared.');
    }

    async function refresh() {
      try {
        const r = await fetch('/health');
        const d = await r.json();
        muted = !!d.muted;
        const wasSpeaking = speaking;
        speaking = !!(d.speaking || d.queue_size > 0);

        const mp = document.getElementById('mutePill');
        mp.textContent = muted ? 'Muted' : 'Voice ON';
        mp.className = 'pill ' + (muted ? 'err' : 'ok');
        document.getElementById('muteBtn').textContent = muted ? 'Unmute' : 'Mute';

        const sp = document.getElementById('speakPill');
        sp.textContent = speaking ? 'Speaking...' : 'Idle';
        sp.className = 'pill ' + (speaking ? 'active' : '');

        const ap = document.getElementById('aiPill');
        const ai = d.ai || {};
        if (ai.connected) {
          ap.textContent = 'AI: ' + (ai.active_model || ai.provider);
          ap.className = 'pill ok';
          banner.style.display = 'none';
        } else {
          ap.textContent = 'AI: Offline';
          ap.className = 'pill warn';
          banner.style.display = 'block';
          banner.innerHTML = 'No AI brain connected yet. On a <strong>4 GB RAM</strong> PC, the fastest free option is a Groq or Gemini API key in <code>C:\\kokoro\\.env</code>.<br>' +
            'Or for 100% offline tiny local AI: <code>winget install Ollama.Ollama</code> then <code>ollama pull qwen2.5:0.5b</code>.';
        }

        if (wasSpeaking && !speaking && resumeAfterSpeak && handsFree.checked && !thinking && !listening && SpeechRecognition) {
          resumeAfterSpeak = false;
          toggleListen();
        } else {
          updateOrb();
        }
      } catch (e) {
        const ap = document.getElementById('aiPill');
        ap.textContent = 'Server Offline';
        ap.className = 'pill err';
      }
    }

    addMsg('assistant', 'At your service, sir. Tap the orb and speak whenever you are ready.');
    refresh();
    setInterval(refresh, 750);
  </script>
</body>
</html>
"""


def load_dotenv_file(env_path: Path) -> None:
    """Load simple KEY=VALUE lines from .env without overriding real environment vars."""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        pass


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


class AIBrain:
    """Talks to free local Ollama or any OpenAI-compatible chat/completions endpoint."""

    def __init__(
        self,
        provider: str,
        base_url: str,
        model: str,
        api_key: str = "",
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    ) -> None:
        self.provider = (provider or DEFAULT_AI_PROVIDER).strip().lower()
        self.base_url = (base_url or DEFAULT_OLLAMA_BASE_URL).strip().rstrip("/")
        self.configured_model = (model or "").strip()
        self.api_key = (api_key or "").strip()
        self.system_prompt = system_prompt
        self._lock = threading.Lock()
        self._history: list[dict[str, str]] = []
        self._last_status_time = 0.0
        self._cached_status: dict[str, Any] = {
            "provider": self.provider,
            "connected": False,
            "active_model": self.configured_model or None,
        }

    def _ollama_origin(self) -> str:
        parsed = urllib.parse.urlparse(self.base_url)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
        return "http://127.0.0.1:11434"

    def _fetch_ollama_models(self, timeout: float = 1.0) -> list[str]:
        url = f"{self._ollama_origin()}/api/tags"
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        models = data.get("models") or []
        names: list[str] = []
        for item in models:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                names.append(item["name"])
        return names

    def _choose_ollama_model(self, available: list[str]) -> str | None:
        if not available:
            return None
        if self.configured_model:
            for name in available:
                if name == self.configured_model or name.split(":", 1)[0] == self.configured_model:
                    return name
        return available[0]

    def _is_native_gemini(self) -> bool:
        if self.provider == "gemini":
            return True
        if "generativelanguage.googleapis.com" in self.base_url and self.api_key.startswith("AQ."):
            return True
        return False

    def status(self, force_refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if not force_refresh and (now - self._last_status_time) < 2.5:
            return dict(self._cached_status)

        if self.provider == "ollama":
            try:
                available = self._fetch_ollama_models(timeout=1.0)
                active = self._choose_ollama_model(available)
                st = {
                    "provider": "ollama",
                    "connected": bool(active),
                    "active_model": active,
                    "available_models": available,
                    "base_url": self.base_url,
                }
            except Exception:
                st = {
                    "provider": "ollama",
                    "connected": False,
                    "active_model": self.configured_model or None,
                    "available_models": [],
                    "base_url": self.base_url,
                }
        elif self._is_native_gemini():
            st = {
                "provider": "gemini",
                "connected": bool(self.api_key),
                "active_model": self.configured_model or "gemini-4-hydrogen",
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
            }
        else:
            st = {
                "provider": self.provider,
                "connected": bool(self.api_key),
                "active_model": self.configured_model or DEFAULT_OPENAI_MODEL,
                "base_url": self.base_url,
            }

        self._last_status_time = now
        self._cached_status = st
        return dict(st)

    def reset(self) -> None:
        with self._lock:
            self._history.clear()

    def _ask_native_gemini(self, msg: str, model: str) -> str:
        """Call Gemini's native generateContent API using x-goog-api-key (required for AQ. keys)."""
        with self._lock:
            contents: list[dict[str, Any]] = []
            for turn in self._history[-MAX_HISTORY_MESSAGES:]:
                role = "model" if turn["role"] == "assistant" else "user"
                contents.append({"role": role, "parts": [{"text": turn["content"]}]})
            contents.append({"role": "user", "parts": [{"text": msg}]})

        payload = json.dumps(
            {
                "systemInstruction": {"parts": [{"text": self.system_prompt}]},
                "contents": contents,
                "generationConfig": {"temperature": 0.6},
            }
        ).encode("utf-8")

        base = self.base_url
        if "generativelanguage.googleapis.com" in base:
            parsed = urllib.parse.urlparse(base)
            base = f"{parsed.scheme}://{parsed.netloc}/v1beta"
        elif not base:
            base = "https://generativelanguage.googleapis.com/v1beta"
        url = f"{base}/models/{urllib.parse.quote(model, safe='.-_')}:generateContent"

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
            "User-Agent": "jarvis-voice/1.0",
        }
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"Gemini HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach Gemini at {url}: {exc.reason}") from exc

        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError("Gemini returned no candidates.")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        texts = [str(p.get("text")) for p in parts if isinstance(p, dict) and p.get("text")]
        reply = "\n".join(texts).strip()
        if not reply:
            raise RuntimeError("Gemini returned an empty reply.")
        return reply

    def ask(self, user_message: str) -> tuple[str, str]:
        """Send a user turn to the AI backend and return (reply_text, model_used)."""
        msg = user_message.strip()
        if not msg:
            raise ValueError("Message cannot be empty.")

        if self.provider == "ollama":
            st = self.status(force_refresh=True)
            if not st.get("connected") or not st.get("active_model"):
                raise RuntimeError(
                    "Local AI (Ollama) is not running or has no model pulled yet. "
                    "In PowerShell, install Ollama (winget install Ollama.Ollama) and run: "
                    "ollama pull qwen2.5:0.5b"
                )
            model = str(st["active_model"])
        else:
            if not self.api_key:
                raise RuntimeError(
                    f"AI_API_KEY is missing for provider '{self.provider}'. "
                    "Set AI_PROVIDER=ollama to use free local AI, or add AI_API_KEY to C:\\kokoro\\.env."
                )
            if self._is_native_gemini():
                model = self.configured_model or "gemini-4-hydrogen"
                reply = self._ask_native_gemini(msg, model)
                with self._lock:
                    self._history.append({"role": "user", "content": msg})
                    self._history.append({"role": "assistant", "content": reply})
                    if len(self._history) > MAX_HISTORY_MESSAGES:
                        self._history = self._history[-MAX_HISTORY_MESSAGES:]
                return reply, model
            model = self.configured_model or DEFAULT_OPENAI_MODEL

        with self._lock:
            messages = [{"role": "system", "content": self.system_prompt}]
            messages.extend(self._history[-MAX_HISTORY_MESSAGES:])
            messages.append({"role": "user", "content": msg})

        payload = json.dumps(
            {
                "model": model,
                "messages": messages,
                "temperature": 0.6,
            }
        ).encode("utf-8")

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "jarvis-voice/1.0",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        url = f"{self.base_url}/chat/completions"
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(f"AI backend HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach AI backend at {url}: {exc.reason}") from exc

        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("AI backend returned no choices.")
        reply_obj = choices[0].get("message") or {}
        reply = str(reply_obj.get("content") or "").strip()
        if not reply:
            raise RuntimeError("AI backend returned an empty reply.")

        with self._lock:
            self._history.append({"role": "user", "content": msg})
            self._history.append({"role": "assistant", "content": reply})
            if len(self._history) > MAX_HISTORY_MESSAGES:
                self._history = self._history[-MAX_HISTORY_MESSAGES:]

        return reply, model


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

    def status(self, ai_status: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            speaking = self._speaking
        out: dict[str, Any] = {
            "status": "ok",
            "voice": self.voice,
            "muted": not is_tts_enabled(self.toggle_file),
            "speaking": speaking,
            "queue_size": self._queue.qsize(),
            "dry_run": self.dry_run,
        }
        if ai_status is not None:
            out["ai"] = ai_status
        return out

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


def make_handler(
    voice_queue: VoiceQueue,
    toggle_file: Path,
    brain: AIBrain | None = None,
) -> type[BaseHTTPRequestHandler]:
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
                ai_st = brain.status() if brain is not None else None
                self._send_json(200, voice_queue.status(ai_status=ai_st))
                return
            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            try:
                raw = self._read_body()
            except ValueError as exc:
                self._send_json(413, {"error": str(exc)})
                return

            if path == "/chat":
                if brain is None:
                    self._send_json(503, {"error": "AI brain is not enabled."})
                    return
                try:
                    data = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
                except json.JSONDecodeError:
                    self._send_json(400, {"error": "Invalid JSON body"})
                    return
                if not isinstance(data, dict):
                    self._send_json(400, {"error": "JSON object expected"})
                    return
                message = str(data.get("message") or data.get("text") or "").strip()
                should_speak = bool(data.get("speak", True))
                if not message:
                    self._send_json(400, {"error": "message is required"})
                    return
                try:
                    reply, model = brain.ask(message)
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                except RuntimeError as exc:
                    self._send_json(503, {"error": str(exc)})
                    return
                queued = False
                if should_speak:
                    qres = voice_queue.enqueue(reply)
                    queued = bool(qres.get("queued"))
                self._send_json(200, {"reply": reply, "model": model, "queued": queued})
                return

            if path == "/reset":
                if brain is not None:
                    brain.reset()
                self._send_json(200, {"reset": True})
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
                ai_st = brain.status() if brain is not None else None
                self._send_json(200, {"stopped": True, **voice_queue.status(ai_status=ai_st)})
                return

            if path == "/mute":
                currently_enabled = is_tts_enabled(toggle_file)
                new_muted = currently_enabled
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
                ai_st = brain.status() if brain is not None else None
                self._send_json(200, voice_queue.status(ai_status=ai_st))
                return

            self._send_json(404, {"error": "Not found"})

    return VoiceHTTPHandler


def build_default_brain(
    provider: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
) -> AIBrain:
    prov = (provider or os.environ.get("AI_PROVIDER") or DEFAULT_AI_PROVIDER).strip().lower()
    if prov == "ollama":
        url = base_url or os.environ.get("AI_BASE_URL") or DEFAULT_OLLAMA_BASE_URL
        mdl = model or os.environ.get("AI_MODEL") or DEFAULT_OLLAMA_MODEL
    elif prov == "gemini":
        url = base_url or os.environ.get("AI_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta"
        mdl = model or os.environ.get("AI_MODEL") or "gemini-4-hydrogen"
    else:
        url = base_url or os.environ.get("AI_BASE_URL") or DEFAULT_OPENAI_BASE_URL
        mdl = model or os.environ.get("AI_MODEL") or DEFAULT_OPENAI_MODEL
    key = api_key if api_key is not None else os.environ.get("AI_API_KEY", "")
    return AIBrain(provider=prov, base_url=url, model=mdl, api_key=key)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Local J.A.R.V.I.S. two-way voice assistant using Kokoro TTS (bm_george) + Ollama."
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Bind port (default: 8787)")
    parser.add_argument("--lang", default=DEFAULT_LANG, help="Kokoro language code (default: b)")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help="Kokoro voice ID (default: bm_george)")
    parser.add_argument("--speed", type=float, default=DEFAULT_SPEED, help="Speech speed multiplier (default: 1.0)")
    parser.add_argument("--ai-provider", default=None, help="AI provider: ollama (default) or openai")
    parser.add_argument("--ai-base-url", default=None, help="OpenAI-compatible base URL")
    parser.add_argument("--ai-model", default=None, help="AI model name (auto-detects installed Ollama model)")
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
        "--open",
        action="store_true",
        help="Open the Voice Assistant UI in the default browser once ready",
    )
    parser.add_argument("--say", default=None, help="Speak one message and exit")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run without loading Kokoro or playing audio (prints what would be spoken)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv_file(Path(__file__).resolve().parent / ".env")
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

    brain = build_default_brain(
        provider=args.ai_provider,
        base_url=args.ai_base_url,
        model=args.ai_model,
    )
    ai_st = brain.status(force_refresh=True)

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

    server = ThreadingHTTPServer((args.host, args.port), make_handler(voice_queue, args.toggle_file, brain=brain))
    url = f"http://{args.host}:{args.port}/"
    print(f"[JARVIS] Open in Edge/Chrome: {url}", flush=True)
    if ai_st.get("connected"):
        print(f"[JARVIS] AI Brain: {ai_st['provider']} ({ai_st.get('active_model')})", flush=True)
    else:
        print("[JARVIS] AI Brain: Ollama not detected yet (install Ollama + run: ollama pull llama3.2:3b)", flush=True)
    print(f"[JARVIS] Mute toggle: {args.toggle_file}", flush=True)
    print("[JARVIS] Ready. Press Ctrl+C to quit.", flush=True)

    if args.open:
        threading.Timer(0.25, lambda: webbrowser.open(url)).start()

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
