# J.A.R.V.I.S. Voice Assistant (Kokoro TTS `bm_george` + Ollama)

Free, local, two-way voice assistant for Windows — **talk into your mic and J.A.R.V.I.S. answers right back aloud** in the British male `bm_george` voice.

## 1. Choose a Free AI Brain

**Best for 4 GB RAM PCs (smart, fast, ~0 extra RAM) — Free Cloud API:**
Create `C:\kokoro\.env` with a free key from [Groq](https://console.groq.com/keys) (no card needed):

```env
AI_PROVIDER=openai
AI_BASE_URL=https://api.groq.com/openai/v1
AI_API_KEY=your_groq_key_here
AI_MODEL=openai/gpt-oss-20b
```

*(Or use Google Gemini's free tier from [Google AI Studio](https://aistudio.google.com/) — recommended for new `AQ.` keys:)*

```env
AI_PROVIDER=gemini
AI_API_KEY=your_gemini_key_here
AI_MODEL=gemini-4-hydrogen
```

**100% Offline Local AI (Ollama):**

```powershell
winget install Ollama.Ollama
ollama pull qwen2.5:0.5b
```

*(Use `qwen2.5:0.5b` — only ~398 MB — on 4 GB RAM PCs. On 8 GB+ RAM PCs you can use `llama3.2:3b` or `qwen2.5:7b` instead. `jarvis_voice.py` auto-detects whichever Ollama model is installed.)*

## 2. Launch J.A.R.V.I.S.

Double-click **`C:\kokoro\start_jarvis_voice.bat`**.

It opens **`http://127.0.0.1:8787/`** in your browser (use **Microsoft Edge** or **Google Chrome** for microphone access):
- Tap the glowing **Talk** orb and ask a question.
- Toggle **Hands-free conversation loop** to keep talking without clicking again.
- Use **Stop**, **Mute**, or **Clear Chat** anytime.

*(Optional: create `C:\kokoro\.env` with `AI_PROVIDER`, `AI_API_KEY`, `AI_MODEL`, and `AI_BASE_URL` if you want to use a hosted OpenAI-compatible provider instead of Ollama.)*

## Other Modes

- **Clipboard Reader (`start_clipboard_voice.bat`):** Speaks any text you copy (`Ctrl+C`) from any app.
- **Codex Session Watcher (`start_voice.bat`):** Speaks finished OpenAI Codex replies from `%USERPROFILE%\.codex\sessions\`.
- **Mute toggle file:** All modes respect `C:\kokoro\tts_enabled.txt` (`on` / `off`).

## HTTP API (`http://127.0.0.1:8787`)

- `GET /health` — voice, mute, queue, and AI status
- `POST /chat` — `{"message": "...", "speak": true}`
- `POST /reset` — clear conversation history
- `POST /speak` — `{"text": "..."}`
- `POST /stop` — stop speaking immediately
- `POST /mute` — `{"muted": true|false}` (or `{}` to toggle)
