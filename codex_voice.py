#!/usr/bin/env python3
"""Local Kokoro TTS bridge that reads finished OpenAI Codex replies aloud.

Designed for Windows (C:\\kokoro\\codex_voice.py) with espeak-ng installed via
espeak-ng.msi, using live audio playback via sounddevice (no .wav accumulation).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any

DEFAULT_LANG = "b"
DEFAULT_VOICE = "bm_george"
DEFAULT_SAMPLE_RATE = 24000
DEFAULT_SPEED = 1.0
DEFAULT_TEST_LINE = "Good morning, sir. All systems are online."
DEFAULT_TOGGLE_FILE = Path(r"C:\kokoro\tts_enabled.txt") if os.name == "nt" else Path("tts_enabled.txt")
ENABLED_VALUES = {"on", "1", "true", "yes", "enabled"}

# Precompiled regexes for stripping non-spoken technical content.
_FENCED_CODE_RE = re.compile(r"(```|~~~)[\s\S]*?(?:\1|\Z)")
_PATCH_BLOCK_RE = re.compile(
    r"\*\*\*\s*Begin Patch\b[\s\S]*?(?:\*\*\*\s*End Patch\b|\Z)",
    re.IGNORECASE,
)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_REF_LINK_DEF_RE = re.compile(r"^\s*\[[^\]]+\]:\s*\S+.*$", re.MULTILINE)
_ANGLE_URL_RE = re.compile(r"<(?:https?|ftp|file)://[^>]+>", re.IGNORECASE)
_URL_RE = re.compile(r"\b(?:https?|ftp|file)://\S+|\bwww\.\S+", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9_-]*(?:\s[^>]*)?>")
_HR_RE = re.compile(r"^\s*(?:[-*_]\s*){3,}$", re.MULTILINE)
_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$", re.MULTILINE)
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_BLOCKQUOTE_RE = re.compile(r"^\s*>\s?", re.MULTILINE)
_TASK_LIST_RE = re.compile(r"^\s*[-*+]\s+\[[ xX]\]\s+", re.MULTILINE)
_BULLET_RE = re.compile(r"^\s*[-*+]\s+", re.MULTILINE)
_ORDERED_LIST_RE = re.compile(r"^\s*\d+[.)]\s+", re.MULTILINE)
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{2,}")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?])")
_EMPTY_PARENS_RE = re.compile(r"\(\s*\)")
_EMPTY_BRACKETS_RE = re.compile(r"\[\s*\]")

_DIFF_START_PREFIXES = (
    "diff --git ",
    "diff -u ",
    "diff -Naur ",
    "--- a/",
    "--- b/",
    "--- /dev/null",
    "+++ a/",
    "+++ b/",
    "+++ /dev/null",
    "@@ ",
    "*** Update File:",
    "*** Add File:",
    "*** Delete File:",
    "*** Move to:",
)
_DIFF_INDEX_RE = re.compile(r"^index [0-9a-f]{4,}\.\.[0-9a-f]{4,}(?:\s+\d+)?$", re.IGNORECASE)
_DIFF_HEADER_META_RE = re.compile(
    r"^(?:new file mode|deleted file mode|similarity index|dissimilarity index|"
    r"rename from|rename to|copy from|copy to|old mode|new mode|Binary files )\b"
)


def configure_windows_espeak() -> None:
    """Help phonemizer locate espeak-ng.msi default install paths on Windows."""
    if os.name != "nt":
        return

    candidates = [
        Path(r"C:\Program Files\eSpeak NG"),
        Path(r"C:\Program Files (x86)\eSpeak NG"),
    ]
    for base in candidates:
        dll = base / "libespeak-ng.dll"
        if dll.is_file():
            os.environ.setdefault("PHONEMIZER_ESPEAK_PATH", str(base))
            os.environ.setdefault("PHONEMIZER_ESPEAK_LIBRARY", str(dll))
            current_path = os.environ.get("PATH", "")
            base_str = str(base)
            if base_str.lower() not in current_path.lower():
                os.environ["PATH"] = f"{base_str};{current_path}" if current_path else base_str
            return


def default_sessions_dir() -> Path:
    codex_home = os.environ.get("CODEX_HOME")
    if codex_home:
        return Path(codex_home) / "sessions"
    return Path.home() / ".codex" / "sessions"


def ensure_toggle_file(toggle_file: Path) -> None:
    toggle_file.parent.mkdir(parents=True, exist_ok=True)
    if not toggle_file.exists():
        toggle_file.write_text("on\n", encoding="utf-8")


def is_tts_enabled(toggle_file: Path) -> bool:
    try:
        raw = toggle_file.read_text(encoding="utf-8-sig").strip().lower()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return raw in ENABLED_VALUES


def _strip_diff_blocks(text: str) -> str:
    """Remove unified diffs, git diff headers, and Codex apply_patch blocks."""
    out: list[str] = []
    in_diff = False

    for line in text.splitlines():
        stripped = line.lstrip()
        if any(stripped.startswith(prefix) for prefix in _DIFF_START_PREFIXES) or _DIFF_INDEX_RE.match(stripped):
            in_diff = True
            continue
        if in_diff:
            if stripped == "":
                in_diff = False
                out.append(line)
                continue
            if (
                line.startswith(("+", "-", " ", "\\ No newline"))
                or _DIFF_HEADER_META_RE.match(stripped)
                or _DIFF_INDEX_RE.match(stripped)
                or any(stripped.startswith(prefix) for prefix in _DIFF_START_PREFIXES)
            ):
                continue
            in_diff = False
        out.append(line)

    return "\n".join(out)


def _replace_markdown_link(match: re.Match[str]) -> str:
    label = match.group(1).strip()
    if not label or _URL_RE.match(label):
        return ""
    return label


def clean_text_for_speech(text: str) -> str:
    """Strip markdown, code blocks, inline code, URLs, and diffs for natural speech."""
    if not text:
        return ""

    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")

    # 1. Remove Codex patch blocks and fenced code blocks first.
    cleaned = _PATCH_BLOCK_RE.sub(" ", cleaned)
    cleaned = _FENCED_CODE_RE.sub(" ", cleaned)

    # 2. Remove unified diff blocks outside fences.
    cleaned = _strip_diff_blocks(cleaned)

    # 3. Remove reference link definitions, images, and turn [label](url) into label.
    cleaned = _REF_LINK_DEF_RE.sub("", cleaned)
    cleaned = _IMAGE_RE.sub(" ", cleaned)
    cleaned = _LINK_RE.sub(_replace_markdown_link, cleaned)

    # 4. Remove inline code and URLs.
    cleaned = _INLINE_CODE_RE.sub(" ", cleaned)
    cleaned = _ANGLE_URL_RE.sub(" ", cleaned)
    cleaned = _URL_RE.sub(" ", cleaned)

    # 5. Remove HTML tags, horizontal rules, and markdown table separators.
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = _HR_RE.sub(" ", cleaned)
    cleaned = _TABLE_SEP_RE.sub(" ", cleaned)

    # 6. Strip markdown structural markers.
    cleaned = _HEADING_RE.sub("", cleaned)
    cleaned = _BLOCKQUOTE_RE.sub("", cleaned)
    cleaned = _TASK_LIST_RE.sub("", cleaned)
    cleaned = _BULLET_RE.sub("", cleaned)
    cleaned = _ORDERED_LIST_RE.sub("", cleaned)

    # 7. Strip emphasis/strikethrough delimiters and table pipes.
    cleaned = cleaned.replace("**", "").replace("__", "").replace("~~", "")
    cleaned = cleaned.replace("*", "").replace("|", ", ")
    # Remove underscore emphasis around words without breaking identifiers if any remain.
    cleaned = re.sub(r"(?<!\w)_+|_+(?!\w)", "", cleaned)
    # Remove stray unmatched backticks.
    cleaned = cleaned.replace("`", "")

    # 8. Tidy whitespace and leftover empty wrappers / punctuation.
    cleaned = _EMPTY_PARENS_RE.sub("", cleaned)
    cleaned = _EMPTY_BRACKETS_RE.sub("", cleaned)
    cleaned = re.sub(r"^\s*[,;:]+\s*", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"(?:,\s*){2,}", ", ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
    cleaned = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
    cleaned = re.sub(r"([,;:])\s*\.", ".", cleaned)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned)

    paragraphs: list[str] = []
    for raw_para in cleaned.split("\n\n"):
        lines = [ln.strip() for ln in raw_para.splitlines() if ln.strip()]
        if not lines:
            continue
        para = " ".join(lines)
        para = _MULTI_SPACE_RE.sub(" ", para).strip()
        para = re.sub(r"\s+([,.;:!?])", r"\1", para)
        if re.search(r"[A-Za-z0-9]", para):
            paragraphs.append(para)

    return "\n\n".join(paragraphs).strip()


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""

    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            if block.strip():
                parts.append(block.strip())
        elif isinstance(block, dict):
            btype = str(block.get("type") or "").lower()
            if btype in ("", "text", "output_text"):
                txt = block.get("text")
                if isinstance(txt, str) and txt.strip():
                    parts.append(txt.strip())
    return "\n\n".join(parts).strip()


class CodexEventParser:
    """Tracks per-turn assistant text across legacy and modern Codex rollout schemas."""

    def __init__(self, speak_all: bool = False) -> None:
        self.speak_all = speak_all
        self._buffered_text: str | None = None
        self._recent_hashes: deque[str] = deque(maxlen=24)
        self._seen_turn_ids: deque[str] = deque(maxlen=64)

    def _is_duplicate(self, text: str, turn_id: str | None = None) -> bool:
        if turn_id and turn_id in self._seen_turn_ids:
            return True
        digest = hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()
        if digest in self._recent_hashes:
            return True
        if turn_id:
            self._seen_turn_ids.append(turn_id)
        self._recent_hashes.append(digest)
        return False

    def feed_record(self, record: dict[str, Any]) -> str | None:
        """Consume one parsed JSONL record; return finished assistant reply text if ready."""
        rec_type = record.get("type")
        payload = record.get("payload")
        if not isinstance(payload, dict):
            return None

        if rec_type == "event_msg":
            ptype = payload.get("type")

            if ptype in ("task_started", "turn_started", "user_message"):
                self._buffered_text = None
                return None

            if ptype == "agent_message":
                msg = payload.get("message")
                if isinstance(msg, str) and msg.strip():
                    text = msg.strip()
                    self._buffered_text = text
                    if self.speak_all and not self._is_duplicate(text):
                        return text
                return None

            if ptype == "item_completed":
                item = payload.get("item")
                if isinstance(item, dict):
                    itype = item.get("type")
                    if itype == "UserMessage":
                        self._buffered_text = None
                    elif itype == "AgentMessage":
                        text = _extract_content_text(item.get("content"))
                        if text:
                            self._buffered_text = text
                            if self.speak_all and not self._is_duplicate(text):
                                return text
                return None

            if ptype in ("task_complete", "turn_complete"):
                last_msg = payload.get("last_agent_message")
                text = last_msg.strip() if isinstance(last_msg, str) and last_msg.strip() else self._buffered_text
                self._buffered_text = None
                turn_id = payload.get("turn_id")
                turn_id_str = str(turn_id) if turn_id is not None else None
                if text and not self._is_duplicate(text, turn_id=turn_id_str):
                    return text
                return None

        elif rec_type == "response_item":
            if payload.get("type") == "message" and payload.get("role") == "assistant":
                text = _extract_content_text(payload.get("content"))
                if text:
                    self._buffered_text = text
                    if self.speak_all and not self._is_duplicate(text):
                        return text

        return None


def find_latest_session_file(sessions_dir: Path) -> Path | None:
    if not sessions_dir.exists():
        return None

    rollouts = list(sessions_dir.rglob("rollout-*.jsonl"))
    candidates = rollouts if rollouts else list(sessions_dir.rglob("*.jsonl"))
    if not candidates:
        return None

    def _mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return -1.0

    return max(candidates, key=_mtime)


class SessionTailer:
    """Follows the latest Codex JSONL session log, ignoring pre-existing entries at startup."""

    def __init__(self, sessions_dir: Path) -> None:
        self.sessions_dir = sessions_dir
        self.current_file: Path | None = None
        self.offset: int = 0
        self.remainder: bytes = b""
        self._known_files: set[Path] = set()
        self._initialized = False

    def initialize(self) -> Path | None:
        if self.sessions_dir.exists():
            self._known_files = set(self.sessions_dir.rglob("*.jsonl"))
        latest = find_latest_session_file(self.sessions_dir)
        self.current_file = latest
        self.remainder = b""
        if latest is not None:
            try:
                self.offset = latest.stat().st_size
            except OSError:
                self.offset = 0
        self._initialized = True
        return latest

    def poll_records(self) -> tuple[list[dict[str, Any]], Path | None]:
        """Return (new_json_records, switched_to_file_or_None)."""
        if not self._initialized:
            self.initialize()

        switched_to: Path | None = None
        latest = find_latest_session_file(self.sessions_dir)

        if latest is not None and latest != self.current_file:
            is_brand_new = latest not in self._known_files
            self._known_files.add(latest)
            self.current_file = latest
            self.remainder = b""
            # Read brand-new sessions from byte 0 so their first reply is spoken.
            # If switching to a pre-existing older file (e.g. reopened/touched), start at EOF.
            if is_brand_new:
                self.offset = 0
            else:
                try:
                    self.offset = latest.stat().st_size
                except OSError:
                    self.offset = 0
            switched_to = latest

        if self.current_file is None:
            return [], switched_to

        try:
            size = self.current_file.stat().st_size
        except OSError:
            return [], switched_to

        if size < self.offset:
            # File was truncated or rotated.
            self.offset = 0
            self.remainder = b""

        if size == self.offset:
            return [], switched_to

        try:
            with self.current_file.open("rb") as fh:
                fh.seek(self.offset)
                chunk = fh.read()
                self.offset = fh.tell()
        except OSError:
            return [], switched_to

        data = self.remainder + chunk
        lines = data.splitlines(keepends=True)
        complete_lines: list[bytes] = []
        if lines and not lines[-1].endswith((b"\n", b"\r")):
            self.remainder = lines.pop()
        else:
            self.remainder = b""
        complete_lines = lines

        records: list[dict[str, Any]] = []
        for raw_line in complete_lines:
            text_line = raw_line.decode("utf-8", errors="replace").strip()
            if not text_line:
                continue
            try:
                obj = json.loads(text_line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                records.append(obj)

        return records, switched_to


class KokoroSpeaker:
    """Wraps Kokoro KPipeline and plays synthesized audio live with sounddevice."""

    def __init__(
        self,
        lang_code: str = DEFAULT_LANG,
        voice: str = DEFAULT_VOICE,
        speed: float = DEFAULT_SPEED,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        toggle_file: Path = DEFAULT_TOGGLE_FILE,
    ) -> None:
        configure_windows_espeak()
        print(f"[JARVIS] Loading Kokoro (lang_code={lang_code!r}, voice={voice!r})...", flush=True)
        import numpy as np
        import sounddevice as sd
        from kokoro import KPipeline

        self._np = np
        self._sd = sd
        self.voice = voice
        self.speed = speed
        self.sample_rate = sample_rate
        self.toggle_file = toggle_file
        self.pipeline = KPipeline(lang_code=lang_code)
        print("[JARVIS] Voice engine ready.", flush=True)

    def stop(self) -> None:
        """Stop active sounddevice playback immediately."""
        try:
            self._sd.stop()
        except Exception:
            pass

    def _to_numpy(self, audio: Any) -> Any:
        if hasattr(audio, "detach"):
            arr = audio.detach().cpu().numpy()
        else:
            arr = self._np.asarray(audio)
        return self._np.asarray(arr, dtype=self._np.float32).squeeze()

    def speak(self, text: str, force: bool = False, cancel_event: Any = None) -> bool:
        """Synthesize and play text live. Returns True if audio played."""
        if not text:
            return False
        if cancel_event is not None and cancel_event.is_set():
            return False
        if not force and not is_tts_enabled(self.toggle_file):
            print("[JARVIS] Muted (tts_enabled.txt is off). Skipping reply.", flush=True)
            return False

        played_any = False
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
        for para in paragraphs:
            if cancel_event is not None and cancel_event.is_set():
                self.stop()
                print("[JARVIS] Speech cancelled.", flush=True)
                return played_any
            if not force and not is_tts_enabled(self.toggle_file):
                self.stop()
                print("[JARVIS] Muted mid-reply. Stopped playback.", flush=True)
                return played_any

            generator = self.pipeline(para, voice=self.voice, speed=self.speed)
            for _graphemes, _phonemes, audio in generator:
                if cancel_event is not None and cancel_event.is_set():
                    self.stop()
                    print("[JARVIS] Speech cancelled.", flush=True)
                    return played_any
                if not force and not is_tts_enabled(self.toggle_file):
                    self.stop()
                    print("[JARVIS] Muted mid-reply. Stopped playback.", flush=True)
                    return played_any

                if audio is None:
                    continue
                samples = self._to_numpy(audio)
                if samples.size == 0:
                    continue

                self._sd.play(samples, samplerate=self.sample_rate)
                played_any = True

                # Poll briefly while audio plays so flipping tts_enabled.txt to 'off'
                # or calling stop() silences playback right away without closing the window.
                duration = float(samples.shape[0]) / float(self.sample_rate)
                deadline = time.monotonic() + duration + 0.05
                while time.monotonic() < deadline:
                    if cancel_event is not None and cancel_event.is_set():
                        self.stop()
                        print("[JARVIS] Speech cancelled.", flush=True)
                        return played_any
                    if not force and not is_tts_enabled(self.toggle_file):
                        self.stop()
                        print("[JARVIS] Muted mid-reply. Stopped playback.", flush=True)
                        return played_any
                    time.sleep(0.08)
                self._sd.wait()

        return played_any


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read finished OpenAI Codex replies aloud using Kokoro TTS (bm_george)."
    )
    parser.add_argument("--lang", default=DEFAULT_LANG, help="Kokoro language code (default: b for British English)")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help="Kokoro voice ID (default: bm_george)")
    parser.add_argument("--speed", type=float, default=DEFAULT_SPEED, help="Speech speed multiplier (default: 1.0)")
    parser.add_argument(
        "--sessions-dir",
        type=Path,
        default=default_sessions_dir(),
        help="Path to Codex sessions directory (default: %%USERPROFILE%%\\.codex\\sessions)",
    )
    parser.add_argument(
        "--toggle-file",
        type=Path,
        default=DEFAULT_TOGGLE_FILE,
        help="Mute toggle file containing 'on' or 'off' (default: C:\\kokoro\\tts_enabled.txt)",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=0.4,
        help="Polling interval in seconds (default: 0.4)",
    )
    parser.add_argument(
        "--speak-all",
        action="store_true",
        help="Speak every assistant message immediately instead of waiting for task_complete",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Import Kokoro, speak one test line, and exit",
    )
    parser.add_argument(
        "--test-text",
        default=DEFAULT_TEST_LINE,
        help="Custom text to speak with --test",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Watch and print cleaned replies without loading Kokoro or playing audio",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    ensure_toggle_file(args.toggle_file)

    if args.test:
        if args.dry_run:
            print(f"[DRY-RUN] Would speak: {args.test_text}", flush=True)
            return 0
        speaker = KokoroSpeaker(
            lang_code=args.lang,
            voice=args.voice,
            speed=args.speed,
            toggle_file=args.toggle_file,
        )
        print(f'[JARVIS] Speaking test line: "{args.test_text}"', flush=True)
        speaker.speak(args.test_text, force=True)
        print("[JARVIS] Test complete.", flush=True)
        return 0

    speaker: KokoroSpeaker | None = None
    if not args.dry_run:
        speaker = KokoroSpeaker(
            lang_code=args.lang,
            voice=args.voice,
            speed=args.speed,
            toggle_file=args.toggle_file,
        )

    tailer = SessionTailer(args.sessions_dir)
    parser = CodexEventParser(speak_all=args.speak_all)
    initial = tailer.initialize()

    state = "ON" if is_tts_enabled(args.toggle_file) else "OFF"
    print(f"[JARVIS] Watching sessions: {args.sessions_dir}", flush=True)
    print(f"[JARVIS] Initial session log: {initial if initial else '(waiting for first session)'}", flush=True)
    print(f"[JARVIS] Mute toggle file: {args.toggle_file} (currently {state})", flush=True)
    print("[JARVIS] Ignoring old history. Ready for new Codex replies. Press Ctrl+C to quit.", flush=True)

    try:
        while True:
            records, switched_to = tailer.poll_records()
            if switched_to is not None:
                parser = CodexEventParser(speak_all=args.speak_all)
                print(f"[JARVIS] Switched to session log: {switched_to}", flush=True)

            for record in records:
                raw_reply = parser.feed_record(record)
                if not raw_reply:
                    continue
                cleaned = clean_text_for_speech(raw_reply)
                if not cleaned:
                    continue

                preview = cleaned if len(cleaned) <= 120 else cleaned[:117] + "..."
                print(f"[JARVIS] Reply: {preview}", flush=True)

                if args.dry_run:
                    if not is_tts_enabled(args.toggle_file):
                        print("[DRY-RUN] Muted via tts_enabled.txt.", flush=True)
                    else:
                        print(f"[DRY-RUN] {cleaned}", flush=True)
                elif speaker is not None:
                    speaker.speak(cleaned)

            time.sleep(max(0.1, args.poll_interval))
    except KeyboardInterrupt:
        print("\n[JARVIS] Shutting down. Goodbye, sir.", flush=True)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
