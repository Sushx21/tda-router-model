# Engineering Handoff Specification — Freefall Windows Desktop App (Vertex AI + Azure Speech Ready)

> **Audience:** AI Coding Agent (Claude Sonnet 5.6) & Engineering Team replicating and extending this voice-and-screen computer-use desktop application inside an enterprise Windows environment.
> **Upstream Base:** `https://github.com/walidboulanouar/freefall.git` — `v0.3.1` + latest `main` commit `c89fa5c` (MIT License).
> **Design Invariant:** **Zero upstream tracked files were modified.** All desktop UI, local bridge, Vertex AI wiring, and Azure Speech (STT/TTS) extensions live cleanly in self-contained additive files.

---

## 1. What Is Working Right Now (Verified End-to-End on Windows x64)

| Feature | Implementation File | Status |
|---|---|---|
| Upstream Freefall Brain + Windows CLI (`mss` capture, Win32 `SendInput`, `WH_KEYBOARD_LL`/`WH_MOUSE_LL` double-Esc kill switch, 4-Layer Safety Gate, 6-Clock Telemetry, MCP Server) | `src/freefall/` (commit `c89fa5c`) | Verified — targeted Windows/protocol/latest pytest suite 100% green |
| Native Windows Desktop Window (Edge WebView2 via `pywebview`, dark Win11 title bar, custom 6-size `.ico`, DPI-aware top-right docking, automatic cleanup on close) | `desktop_app.py`, `ui/freefall.ico` | Verified — `pythonw.exe` smoke launch exit `0`, visibly docked inside 200% DPI work area |
| Authentic Minimal Freefall UI (circular coral mic button, `Demo` / `Dry-run` / `Drive` switch, `Now` step timeline, interactive confirmation pill, `Settings` modal with editable model picker, `Ping`, `Test TTS`, `Doctor`) | `ui/index.html` | Verified — zero external CDNs (100% air-gap compatible), zero clipping |
| Loopback API Bridge (`127.0.0.1` only, per-launch 32-byte `X-Freefall-UI-Token` CSRF protection, RAM-only session key vault, cursor-based SSE streaming) | `ui_server.py` | Verified — CSRF `401`, SSE 36-event demo, Drive `live_confirm` pipe tested |
| **Vertex AI Plug-In Wiring** (`vertex:gemini-2.5-flash` / `VERTEX_AI_API_KEY` + `VERTEX_AI_BASE_URL` mapped cleanly onto Freefall's `GeminiProvider`) | `ui_server.py` (`_effective_env`, `_normalize_provider_spec`) | Verified — ready to plug `VERTEX_AI_API_KEY` |
| **Azure Speech STT + Neural TTS Plug-In** (`AZURE_SPEECH_KEY` + `AZURE_SPEECH_REGION` via pure `httpx`, zero extra SDKs) + automatic Windows offline `System.Speech` fallback | `ui_server.py` (`_transcribe_azure_stt`, `_synthesize_azure_tts`, `_transcribe_windows_offline`, `_synthesize_windows_offline`) | Verified — local `sounddevice` 16 kHz capture + offline STT/TTS verified; Azure REST endpoints wired |
| Portable Windows First-Time Setup & CLI Wrapper | `setup-desktop.cmd`, `run-freefall.ps1`, `open-freefall-ui.cmd`, `.env.desktop.example` | Verified |
| Technical Architecture PDF (6 pages) | `Freefall_How_It_Works.pdf` | Verified visually |

---

## 2. File Map (Everything Added Around Upstream `freefall`)

```text
freefall/
├── src/freefall/                 # Untouched upstream Python Brain + Windows CLI (commit c89fa5c)
├── clients/windows/              # Untouched upstream Rust Windows client (WinRT Capture, UIA, WiX 5 MSI)
├── protocol/                     # Untouched JSON Schema v1 client-brain wire contract
├── desktop_app.py                # Native WebView2 window launcher (runs embedded ui_server on daemon thread)
├── ui_server.py                  # Authenticated 127.0.0.1 Starlette bridge (SSE, Mic, STT, TTS, Vertex, Safety)
├── ui/
│   ├── index.html                # Self-contained dark authentic Freefall UI (zero CDN dependencies)
│   ├── freefall.ico              # Multi-resolution (16..256px) Windows app icon
│   └── freefall-icon.png         # 256px source icon tile
├── setup-desktop.cmd             # One-click fresh-PC installer (.venv + voice + pywebview + .lnk shortcut)
├── run-freefall.ps1              # PowerShell CLI wrapper (loads .env into process env only)
├── open-freefall-ui.cmd          # Fallback Chrome/Edge --app= launcher
├── .env.desktop.example          # Secret-free env template (Vertex AI + Azure Speech + all providers)
├── Freefall_How_It_Works.pdf     # 6-page technical architecture & quickstart guide
└── HANDOFF_FOR_SONNET.md         # This handoff specification
```

---

## 3. Plug-In Contracts: Vertex AI & Azure Speech

### A. Vertex AI (Vision Planner)
Freefall's `src/freefall/providers/gemini.py` constructs:
```text
POST {base_url}/models/{model}:streamGenerateContent?alt=sse
Header: x-goog-api-key: <key>
```
This matches **Google Cloud Vertex AI Express Mode** directly with zero changes to upstream code:
- **Env vars:**
  - `VERTEX_AI_API_KEY=<your-vertex-api-key>`
  - `VERTEX_AI_BASE_URL=https://aiplatform.googleapis.com/v1/publishers/google` (default; override for project/regional endpoints: `https://{REGION}-aiplatform.googleapis.com/v1/projects/{PROJECT_ID}/locations/{REGION}/publishers/google`).
- **UI Provider Spec:** Select or type `vertex:gemini-2.5-flash` (or `vertex:gemini-2.5-pro`). `ui_server.py` normalizes `vertex:<model>` → `gemini:<model>` and injects `GEMINI_API_KEY` + `FREEFALL_GEMINI_BASE_URL` strictly into the child `freefall` subprocess environment.
- **Enterprise Upgrade Note for Sonnet 5.6:**
  - If the enterprise Vertex endpoint requires **OAuth2 / ADC Bearer tokens** (`Authorization: Bearer $(gcloud auth print-access-token)`) instead of `x-goog-api-key`, either:
    1. Use Freefall's `openai-compatible:<model>` provider pointed at Vertex's OpenAI-compatible endpoint (`https://{REGION}-aiplatform.googleapis.com/v1beta1/projects/{PROJECT}/locations/{REGION}/endpoints/openapi`) with a refreshed Bearer token in `OPENAI_COMPATIBLE_API_KEY`, **or**
    2. Add a small `src/freefall/providers/vertex.py` subclass of `GeminiProvider` that swaps `x-goog-api-key` for `Authorization: Bearer <token>` using `google-auth` / corporate token broker.

### B. Azure Speech (Single Key → Both STT & Neural TTS)
Implemented directly over `httpx` in `ui_server.py` (no `azure-cognitiveservices-speech` native SDK bloat):
- **Env vars:**
  - `AZURE_SPEECH_KEY=<your-azure-speech-key>`
  - `AZURE_SPEECH_REGION=centralindia` (or `eastus`, `southeastasia`, etc.)
  - `AZURE_SPEECH_VOICE=en-IN-NeerjaNeural` (default; any Azure Neural voice works)
  - `AZURE_SPEECH_LANGUAGE=en-IN` (supports `en-IN`, `en-US`, `hi-IN`, etc.)
- **Azure STT (`POST /api/voice/stop` with `stt="auto"` or `"azure"`):**
  - Captures real 16 kHz mono PCM16 audio via `sounddevice.RawInputStream`.
  - Posts WAV directly to `https://{region}.stt.speech.microsoft.com/speech/recognition/conversation/cognitiveservices/v1?language={lang}` with `Ocp-Apim-Subscription-Key`.
  - Parses `DisplayText`.
- **Azure Neural TTS (`POST /api/tts`):**
  - Sends XML-escaped SSML to `https://{region}.tts.speech.microsoft.com/cognitiveservices/v1` with `X-Microsoft-OutputFormat: audio-24khz-48kbitrate-mono-mp3`.
  - Returns `audio/mpeg` to the desktop window when **Speak replies** is checked (plays `say "..."` responses).
- **Offline Fallback:** If `AZURE_SPEECH_KEY` is empty, both STT and TTS automatically fall back to built-in Windows `System.Speech` (zero network, zero key).
- **Enterprise Private Endpoint Note for Sonnet 5.6:** If Azure Speech uses a **Private Link / Custom Subdomain** (`https://<resource>.cognitiveservices.azure.com/...`), add `AZURE_SPEECH_ENDPOINT` support in `_transcribe_azure_stt` and `_synthesize_azure_tts` to replace the `{region}.stt/tts.speech.microsoft.com` host.

---

## 4. Six Real-World Windows Bugs Already Caught & Solved (Do Not Regress!)

1. **Windows Smart App Control / WDAC Blocks Unsigned `.exe` Launchers:**
   - Locally compiled C# / PyInstaller unsigned `.exe` binaries fail with `An Application Control policy has blocked this file`.
   - **Current Solution:** Launch via officially **PSF-signed** `.venv\Scripts\pythonw.exe` through a Windows `.lnk` shortcut (`Freefall Studio.lnk` created by `setup-desktop.cmd`).
   - **Enterprise Solution:** Compile `clients/windows/packaging/build-msi.ps1` (Rust `freefall-windows` + signed embeddable Python + WiX 5) and sign with the corporate **Authenticode** certificate.

2. **`pythonw.exe` + `uvicorn` Silent Startup Crash:**
   - Under `pythonw.exe`, `sys.stdout` and `sys.stderr` are `None`. Uvicorn's default log formatter calls `sys.stderr.isatty()` and crashes immediately.
   - **Required Fix (in `desktop_app.py`):** `_ensure_streams()` redirects `None` streams to `.scratch/desktop_app.log` at import time AND passes `log_config=None` to `uvicorn.Config(...)`.

3. **High-DPI (`2880x1800` @200%) Off-Screen Window Placement:**
   - `SystemParametersInfoW(SPI_GETWORKAREA)` returns **physical** pixels (`2880`) when DPI-aware, while `pywebview` multiplies `x, y, width, height` by the system DPI scale (`2.0`), pushing the window to `x = 4632` (off-screen!).
   - **Required Fix (in `desktop_app.py`):** Divide work-area bounds by `GetDpiForSystem() / 96.0` before passing to `webview.create_window`, AND enforce a post-shown `GetWindowRect` → `SetWindowPos` clamp inside `_style_native_window()`.

4. **Edge WebView2 Blocks `webkitSpeechRecognition` (`error: network`):**
   - Never rely on browser `SpeechRecognition` inside WebView2.
   - **Required Fix:** Record 16 kHz mono PCM16 locally in Python via `sounddevice` (`_MicRecorder`) and transcribe server-side via Azure Speech STT, Freefall `make_stt`, or Windows offline fallback.

5. **Freefall's `typed_text` Scrubber Rewrites Its Own `--live` Prompt:**
   - `src/freefall/cli.py` calls `ask_line("Type 'live' to continue: ")`, which Freefall's own `typed_text` stdout scrubber rewrites to `Type [typed 4 chars: text] to continue: `.
   - **Required Fix (in `ui_server.py`):** Detect `("type " in low_tail and "to continue:" in low_tail)` and reply `"live"` on user approval (`Go Live` button).

6. **Upstream Issue `#3034` (Stale Queued Tasks in `~/.freefall/tasks.sqlite`):**
   - Interrupted runs can leave pending tasks in `tasks.sqlite` that get injected into later prompts.
   - **Required Fix (in `ui_server.py`):** `_clear_stale_queued_tasks()` runs automatically on Stop and via `POST /api/tasks/clear`.

---

## 5. Security Invariants Maintained

- **Loopback Only:** Bridge binds strictly to `127.0.0.1` (random free port if `8787` is busy).
- **CSRF Protection:** Every `/api/*` route validates loopback `Host`/`Origin` AND constant-time `hmac.compare_digest` against a per-launch 32-byte `X-Freefall-UI-Token`.
- **Zero Disk Secret Leakage:** Keys pasted in Settings live strictly in process RAM (`_SESSION_KEYS`), are never echoed back in API responses, and `.env` is gitignored and excluded from zips.
- **Zero Telemetry & Fail-Closed Safety Gate:** Upstream 4-layer `SafetyGate` (Windows CMD/PowerShell/Defender hard deny, always-confirm logins/payments/signatures/Alt+F4, timeout fails closed, `OUR_TAG` input tagging, `Esc` twice kill switch) remains 100% intact.

---

## 6. Quick Replication & Verification Steps (For Sonnet 5.6)

```powershell
# 1. Unzip archive (or clone repo) and run one-time setup
cd freefall
.\setup-desktop.cmd

# 2. Paste VERTEX_AI_API_KEY + AZURE_SPEECH_KEY into .env (or inside Settings gear in the app)

# 3. Verify health, desktop window, and unit tests
.\.venv\Scripts\python.exe desktop_app.py --check
.\.venv\Scripts\pythonw.exe desktop_app.py --smoke-window
.\.venv\Scripts\pytest.exe -q tests/test_windows_input.py tests/test_windows_hook.py tests/test_protocol_spec.py

# 4. Launch the desktop app
Start-Process ".\Freefall Studio.lnk"
```

### Recommended Enterprise Replication Backlog (Next Phase for Sonnet 5.6)
1. **Custom Domain Safety Rules (`src/freefall/safety/gate.py`):** Add always-confirm rules for ERP financial postings (e.g., SAP T-codes), SCADA/MES write controls, and external email recipients.
2. **Private Mode + UIA (`clients/windows/`):** Compile the Rust `freefall-windows` client with corporate Authenticode signing and WiX 5 MSI (`clients/windows/packaging/build-msi.ps1`) to enable Background mode (`--private saplogon`) where the agent operates inside one bound app without moving the user's cursor.
3. **Vault / PAM Blackout (`clients/windows/src/winlist.rs`):** Add corporate password/PAM windows (CyberArk, SAP Secure Login) to the frame-blackout list.
4. **Enterprise Auth & Logging:** Replace API keys with corporate OAuth2 / Entra ID / Vertex ADC token brokers, lock `~/.config/freefall/config.toml` via GPO (`allowed_providers`, `allowed_deciders`), and ship redacted `runs/*.jsonl` logs to corporate SIEM.
