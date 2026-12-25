# Engineering Handoff Specification — Aura Windows Desktop App (Powered by Freefall, Vertex AI + Azure Speech Ready)

> **Audience:** AI Coding Agent (Claude Sonnet 5.6) & Engineering Team replicating and extending **Aura**, a voice-and-screen computer-use desktop application for enterprise Windows environments.
> **Product Identity:** **Aura** (official Tata Blue / Pantone 2727 C `#307FE2` hue + 100% solid opaque dark royal-slate UI; app name stays strictly **Aura**).
> **Upstream Engine:** `https://github.com/walidboulanouar/freefall.git` — `v0.3.1` + latest `main` commit `c89fa5c` (MIT License).
> **Design Invariant:** **Zero upstream tracked files were modified.** All Aura branding, opaque Tata Steel Blue UI, local bridge, Vertex AI wiring, and Azure Speech (STT/TTS) extensions live cleanly in self-contained additive files so future upstream Freefall updates subsume cleanly.

---

## 1. What Is Working Right Now (Verified End-to-End on Windows x64)

| Feature | Implementation File | Status |
|---|---|---|
| Upstream Freefall Brain + Windows CLI (`mss` capture, Win32 `SendInput`, `WH_KEYBOARD_LL`/`WH_MOUSE_LL` double-Esc kill switch, 4-Layer Safety Gate, 6-Clock Telemetry, MCP Server) | `src/freefall/` (commit `c89fa5c`) | Verified — targeted Windows/protocol/latest pytest suite 100% green |
| Native Windows Desktop Window (`Aura` — solid opaque Edge WebView2 via `pywebview`, Win11 `DWMSBT_NONE` opaque frame, `#0E1525` caption, `#307FE2` Pantone 2727 C Tata Blue border, custom 7-size `aura.ico`, DPI-aware top-right docking, automatic cleanup on close) | `desktop_app.py`, `ui/aura.ico` | Verified — `pythonw.exe` smoke launch exit `0`, visibly docked inside 200% DPI work area |
| Aura Opaque Tata Steel Blue UI (blue circular mic button, curated 2-mode `Dry-run` / `Drive` switch, `Now` step timeline, solid opaque cards & modal, interactive confirmation pill, `Settings` modal with editable model picker including `fake:demo`, `Ping`, `Test TTS`, `Doctor`) | `ui/index.html` | Verified — zero external CDNs (100% air-gap compatible), zero translucency, zero clipping |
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
│   ├── index.html                # Self-contained opaque Tata Steel Blue Aura UI (zero CDN dependencies)
│   ├── aura.ico                  # Multi-resolution (16..256px) Tata Steel Blue Aura Windows app icon
│   └── aura-icon.png             # 256px source Aura icon tile
├── setup-desktop.cmd             # One-click fresh-PC installer (.venv + voice + pywebview + Aura.lnk)
├── run-freefall.ps1              # PowerShell CLI wrapper (loads .env into process env only)
├── open-freefall-ui.cmd          # Fallback Chrome/Edge --app= launcher
├── .env.desktop.example          # Secret-free env template (Vertex AI + Azure Speech + all providers)
├── Freefall_How_It_Works.pdf             # 6-page technical architecture & quickstart guide
├── Aura_Architecture_Explorer.html       # Offline interactive visual guide (inner workings, files, inference speedup simulator)
├── HANDOFF_FOR_SONNET.md                 # This engineering handoff, upstream subsumption & latency optimization spec
└── ENTERPRISE_SECURITY_AND_ROLLOUT.md    # CISO / VAPT threat model, security controls & fleet laptop rollout playbook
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
  - Automatically enables **Speak replies** whenever `AZURE_SPEECH_KEY` is configured (in `.env` or Settings) and plays `say "..."` responses (or `done "..."` summary if no `say` line was emitted).
- **Offline Fallback:** If `AZURE_SPEECH_KEY` is empty, both STT and TTS automatically fall back to built-in Windows `System.Speech` (zero network, zero key).
- **Enterprise Private Endpoint Note for Sonnet 5.6:** If Azure Speech uses a **Private Link / Custom Subdomain** (`https://<resource>.cognitiveservices.azure.com/...`), add `AZURE_SPEECH_ENDPOINT` support in `_transcribe_azure_stt` and `_synthesize_azure_tts` to replace the `{region}.stt/tts.speech.microsoft.com` host.

---

## 4. Six Real-World Windows Bugs Already Caught & Solved (Do Not Regress!)

1. **Windows Smart App Control / WDAC Blocks Unsigned `.exe` Launchers:**
   - Locally compiled C# / PyInstaller unsigned `.exe` binaries fail with `An Application Control policy has blocked this file`.
   - **Current Solution:** Launch via officially **PSF-signed** `.venv\Scripts\pythonw.exe` through a Windows `.lnk` shortcut (`Aura.lnk` created by `setup-desktop.cmd`).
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
Start-Process ".\Aura.lnk"
```

---

## 6B. Aura Brand Identity & Opaque Tata Steel Blue Design System (Preserve in Replication)

Sonnet 5.6 must preserve this exact visual & brand identity on top of the untouched upstream `freefall` engine:

- **Product Name:** **`Aura`** everywhere user-facing (`window_title="Aura"`, `<title>Aura</title>`, header label `Aura`, input placeholder `Ask Aura to do something`, `AppUserModelID="Aura.Desktop.0.3"`, shortcut `Aura.lnk`, icon `ui/aura.ico` + `ui/aura-icon.png`, TTS test `"Aura voice is ready."`, User-Agent `AuraDesktop`).
- **Engine Layer Untouched:** Internal Python package imports (`src/freefall/`), protocol schema (`protocol/`), and CLI commands (`freefall run`, `freefall serve`, `freefall doctor`) remain named `freefall` so upstream GitHub updates continue to merge with zero conflicts.
- **100% Solid Opaque Window & Cards (No Transparency / No Frosted Glass):**
  - `desktop_app.py` explicitly sets `transparent=False`, `background_color="#0E1525"`, and applies Win11 DWM attributes:
    - `DWMWA_SYSTEMBACKDROP_TYPE (38) = 1` (`DWMSBT_NONE` — disables Mica/Acrylic translucency)
    - `DWMWA_CAPTION_COLOR (35) = 0x0025150E` (`#0E1525` solid opaque royal-slate title bar)
    - `DWMWA_BORDER_COLOR (34) = 0x00E27F30` (`#307FE2` official Tata Blue / Pantone 2727 C window border)
  - All boxes in `ui/index.html` (`.ask-bar`, `.mode-seg`, `.now-card`, `.voice-strip`, `.confirm-card`, `.modal-bg`, `.modal`, `.raw-log`, `.step-icon`) use **solid opaque hex backgrounds** (zero `rgba` translucent boxes).
- **Official Tata Blue Hue — Pantone 2727 C (`#307FE2`) Tokens (Replaces All Upstream Orange/Coral; App Name Stays `Aura`):**
  | Token | Hex | Usage |
  |---|---|---|
  | `--brand` | `#307FE2` | Primary Tata Blue (**Pantone 2727 C**, `RGB 48,127,226`) — active mode tab, `Run` / `Allow` / `Go Live` buttons, recording mic, Aura icon tile, Win11 border |
  | `--brand-hover` | `#3F8EF0` | Hover state for primary blue buttons |
  | `--brand-light` | `#5CA0F2` | Active borders, focus rings, mic ring, live audio meter, working/listening status dot |
  | `--brand-sky` | `#A3CEFF` | High-contrast icons, checkmarks, halo accent on dark surfaces |
  | `--brand-fill` | `#152D54` | Solid opaque royal-blue fill (idle mic button, active voice strip, step check badges) |
  | `--bg` | `#0E1525` | Solid opaque window background & title bar |
  | `--surface` | `#162138` | Solid opaque card/box surface (`.ask-bar`, `.now-card`, `.modal`) |
  | `--surface-2` | `#1E2E4E` | Solid elevated controls (secondary buttons, chips, tags) |
  | `--surface-recess` | `#0A101D` | Solid recessed tracks (mode switcher, raw log, doctor console) |
  | `--border` / `--border-hi` | `#2A406B` / `#3B5B96` | Crisp borders separating opaque boxes cleanly |

### Recommended Enterprise Replication Backlog (Next Phase for Sonnet 5.6)
1. **Custom Domain Safety Rules (`src/freefall/safety/gate.py`):** Add always-confirm rules for ERP financial postings (e.g., SAP T-codes), SCADA/MES write controls, and external email recipients.
2. **Private / Background Mode + UIA (`clients/windows/`):** Compile the Rust `freefall-windows` client with corporate Authenticode signing and WiX 5 MSI (`clients/windows/packaging/build-msi.ps1`) to unlock the **3rd execution mode (`Background` / `--private <app>`)**, where the agent operates inside one bound app without moving the user's cursor.
3. **Vault / PAM Blackout (`clients/windows/src/winlist.rs`):** Add corporate password/PAM windows (CyberArk, SAP Secure Login) to the frame-blackout list.
4. **Enterprise Auth & Logging:** Replace API keys with corporate OAuth2 / Entra ID / Vertex ADC token brokers, lock `~/.config/freefall/config.toml` via GPO (`allowed_providers`, `allowed_deciders`), and ship redacted `runs/*.jsonl` logs to corporate SIEM.
5. **Security & Fleet Operationalisation Playbook:** Follow [`ENTERPRISE_SECURITY_AND_ROLLOUT.md`](ENTERPRISE_SECURITY_AND_ROLLOUT.md) for the complete 12-challenge VAPT threat model, Intune/GPO/WDAC/EDR signing & policy-lock steps, OT/SCADA exclusion rules, and 7-phase corporate laptop rollout plan.

---

## 7. Mode Curation Decision (`Dry-run` | `Drive` Today → `Background` Next)

The desktop UI intentionally curates the mode switch down to **2 primary modes** instead of 3:

| Mode | In UI Today? | Role & Rationale |
|---|---|---|
| **Dry-run** (Default) | **Yes** | Runs your real model (Vertex AI / Gemini / Claude / etc.) on the live screen, prints every planned command and Safety Gate verdict in `Now`, and **clicks nothing**. Essential for safe validation. |
| **Drive** | **Yes** | Executes real mouse/keyboard input (`--live`) with mandatory live confirmation, Safety Gate prompts, and **Esc twice** kill switch. Essential for real task execution. |
| **Demo (`fake:demo`)** | Moved to **Settings** | `Demo` is a scripted mock *model*, not an execution mode. Keeping it in the primary mode bar confused users. It now lives cleanly in **Settings → Planner model (`fake:demo`)** and serves only as an automatic zero-key fallback on a brand-new PC. |
| **Background (`--private <app>`)** | **Unlock in Phase 2** | Upstream's true 3rd mode (`assets/freefall-app-popover-dark.png`). Works inside one bound app via Windows UI Automation (`#N` controls) while the user's pointer stays free. Add this 3rd tab back to `ui/index.html` once Sonnet 5.6 compiles & signs `clients/windows/` (Rust) and connects `ui_server.py` to `freefall serve` (`ws://127.0.0.1:8765/v1/session`). |

---

## 8. Upstream GitHub Subsumption Protocol (Continuous Ingestion from `walidboulanouar/freefall`)

> **Directive for Claude Sonnet 5.6:** Treat `https://github.com/walidboulanouar/freefall` (currently pinned at `c89fa5c`) as a **living upstream engine**. Whenever asked to upgrade, harden, or absorb new best abilities from upstream GitHub, execute the protocol below so the replicated enterprise app continuously gains upstream breakthroughs without losing corporate security or desktop wrappers.

### A. Why Zero-Conflict Subsumption Works Here
- **Strict Separation Rule:** Keep upstream `src/freefall/`, `clients/windows/`, and `protocol/` untouched (or isolate enterprise policy hooks into small, clearly marked plugin modules such as `src/freefall/providers/vertex_adc.py` and `src/freefall/safety/enterprise_rules.py`).
- All desktop UI, loopback bridge, and Azure/Vertex adapter code lives in sibling files (`desktop_app.py`, `ui_server.py`, `ui/`), so upstream `git merge` / `git cherry-pick` updates apply cleanly.

### B. Exact Upstream Sync & Audit Workflow (For Sonnet 5.6)
```powershell
# 1. Fetch latest upstream commits & tags (read-only)
git remote add upstream https://github.com/walidboulanouar/freefall.git 2>$null
git fetch upstream --tags

# 2. Inspect incremental changes since last pinned baseline (c89fa5c)
git log c89fa5c..upstream/main --oneline --stat
git diff c89fa5c..upstream/main -- src/freefall/safety/ clients/windows/ src/freefall/providers/ src/freefall/brain/

# 3. Verify release integrity if pulling a tagged release
#    Check SHA256SUMS + freefall-sbom.spdx.json + SECURITY.md notes before merging.

# 4. Merge or cherry-pick approved commits onto an upgrade branch
git checkout -b upstream-sync-$(Get-Date -Format yyyy-MM-dd)
git merge --no-commit upstream/main   # or cherry-pick specific commits

# 5. Exclude upstream .github/workflows/* if corporate repo forbids external CI workflows
git checkout HEAD -- .github/workflows 2>$null

# 6. Run full offline regression & Windows desktop smoke checks before promoting
.\.venv\Scripts\pytest.exe -q tests/test_windows_input.py tests/test_windows_hook.py tests/test_protocol_spec.py tests/test_model_connections.py tests/test_provider_warm.py
.\.venv\Scripts\python.exe desktop_app.py --check
.\.venv\Scripts\pythonw.exe desktop_app.py --smoke-window
```

### C. Upstream Capabilities Matrix — What to Subsume vs. Adapt vs. Gate

#### 1. Auto-Subsume (Always Pull Incremental Improvements)
| Upstream Area | Key Paths | Best Abilities to Subsume Continuously |
|---|---|---|
| **4-Layer Safety Gate** | `src/freefall/safety/` | New disguised Windows shell/PowerShell obfuscation catches (`d^el`, carets, backticks, `-EncodedCommand`), Hinglish & multilingual triggers, double-send protection, repeat/loop guards, always-confirm credential/payment/signature rules. |
| **Windows Native Client & UIA** | `clients/windows/src/` | WinRT Graphics Capture improvements, Background mode UIA typing verification (e.g. `#1155` read-back & no-activate e2e fixes), password-manager window blackout (`winlist.rs`), Windows key/hotkey fixes, WiX 5 MSI packaging. |
| **Brain Speed & Reliability** | `src/freefall/brain/`, `src/freefall/server/` | Warmed HTTP/2 model connections (`test_provider_warm.py`), `brain/settle.py` frame settle timing, repeat guard, task-list reliability (watch upstream `#3034` fix so `_clear_stale_queued_tasks` can retire once fixed upstream), port-in-use recovery. |
| **Instant Zero-Latency Commands** | `src/freefall/instant.py` | Sub-25ms deterministic commands (`scroll`, `zoom`, `next tab`, `click`, `type`, `open`, `again`) that skip LLM latency and API cost entirely while still passing through Safety Gate. |
| **Protocol & Telemetry** | `protocol/`, `src/freefall/replay.py`, `src/freefall/bench.py` | Schema v1 client-brain JSON contract updates, Six Clocks timing telemetry, offline latency benchmarks (`make bench-speed`). |

#### 2. Subsume & Adapt to Enterprise Stack (High-Leverage Upgrades Already in `c89fa5c`+)
| Upstream Capability | Upstream Entry Point | Enterprise Adaptation for Sonnet 5.6 |
|---|---|---|
| **Background + Private Mode** | `clients/windows/` (`--mode background --private <app>`) + `freefall serve` | Compile & Authenticode-sign the Rust client, then add the **Background** tab back to `ui/index.html` with an app picker so the agent operates inside one bound ERP/Office window without touching the user's cursor or capturing other windows. |
| **MCP Server (`freefall mcp`)** | `src/freefall/mcp/` | Expose `freefall_observe`, `freefall_run_task`, `freefall_act`, `freefall_decide`, and `freefall_set_mode` over loopback/authenticated HTTP (`FREEFALL_MCP_TOKEN`) so enterprise agents (Claude/Vertex orchestrators) can drive desktop apps through the exact same Safety Gate. |
| **Full-Duplex Live Voice + Screen** | `src/freefall/providers/gemini_live.py` (`gemini-live:<model>`) | Adapt to corporate Vertex AI Live/WebSocket endpoint for barge-in voice ("stop" interrupts immediately, sees screen continuously at ~1 fps while speaking). |
| **On-Device Offline STT (Air-Gapped Plants)** | `freefall speech-model install parakeet:v3` / `canary:180m-flash` / `whisper-local` | Mirror pinned SHA-256 ONNX/GGML weights internally (do not pull live from Hugging Face on plant PCs) so factory/air-gapped workstations get accurate local STT with zero cloud audio egress. |
| **Fast Typed Decision Models** | `src/freefall/decide/` (`structured:<provider>`, `nemotron`) | Replace heuristic `local` decider with either `structured:vertex:gemini-2.5-flash` or self-hosted **Nemotron 3.5 Decision 8B** on internal vLLM/SGLang (`FREEFALL_NEMOTRON_BASE_URL`) for sub-second risk & step-done checks. |
| **Optional Pointer Grounding Lane** | `FREEFALL_POINTER=dexter` (`Dexter-1 0.8B`) | Self-host Dexter-1 on an internal GPU behind `wss://` + `FREEFALL_DEXTER_KEY` for ~130 ms pixel targeting on dense legacy Windows UIs without sending extra high-res turns to cloud LLMs. |
| **Per-App Notes & Routines Replay** | `freefall notes`, `src/freefall/routines/` | Enable SOP guardrails per Windows app (e.g., formatting conventions in Outlook/SAP) and deterministic replay of approved multi-step routines across Windows UIA controls. |
| **Guide Mode (Explain & Annotate, Never Click)** | Upstream `guide` mode (`point`, `circle`, `arrow`, `highlight`) | Port the macOS transparent click-through overlay concept to Windows (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST`) for operator training and SOP walkthroughs where the agent visually highlights buttons without clicking. |

#### 3. Gate / Do Not Subsume Automatically
- **Upstream `.github/workflows/*`:** Never copy upstream GitHub Actions workflows into internal repositories.
- **Unapproved Consumer Routes:** Keep consumer `chatgpt:` (Codex login), public `openrouter:`, and unverified external downloads disabled via corporate GPO `config.toml` (`allowed_providers`, `allowed_deciders`).
- **Auto-Updaters Without Corporate Signing:** Keep upstream auto-update disabled until pointing exclusively at the enterprise's signed MSI distribution server.

### D. Upstream Watchlist (Active Issues & Branches Checked at Pin `c89fa5c`)
- **`#3034` (Stale queued tasks in `tasks.sqlite`):** Currently mitigated in `ui_server.py` (`_clear_stale_queued_tasks`); check upstream commits before retiring workaround.
- **Windows Background Typing (`#1155` / branch `tmp/win-e2e-no-activate`):** Upstream is actively hardening non-activated Background typing and UIA verification on Windows — pull these fixes as soon as they land on `upstream/main`.
- **Windows Client Maturity (`v0.3.1` preview → GA):** Track `docs/release-notes/` on every upstream minor release (`v0.3.2`, `v0.4.0+`) for Windows capture, DPI, and MSI signing improvements.

---

## 9. Latency & Inference Acceleration Engineering Guide (Closing the Gap to Skydive)

> **Measured Reality (as of `c89fa5c`):** Freefall's own internal overhead is only **23–46 ms** (instant commands **~23 ms**, planner dispatch **~46 ms**, brain launch **~158 ms**). End-to-end latency is **~95% dominated by model Time-To-First-Token (TTFT), per-run process startup, STT wait, and safety-decider round trips** — NOT by Freefall's Python code.

### A. Real-World Latency Budget Breakdown (Current Phase 1 vs. Optimized Phase 2)

| Stage | Phase 1 Today (`freefall run` per request) | Phase 2 Optimized (Persistent Brain + UIA + Live) | Primary Bottleneck & Fix |
|---|---:|---:|---|
| 1. Process / Session Cold Start | ~350–500 ms | **0 ms** (already running) | Switch `ui_server.py` from spawning `python -m freefall run` per request to a **persistent `freefall serve` WebSocket brain** (`ws://127.0.0.1:8765/v1/session`). Keeps HTTP/2 TLS connections warm (`test_provider_warm.py`) and preserves ~80% prompt-prefix cache. |
| 2. Voice Transcription (STT) | ~250–450 ms (post-stop WAV upload) | **~80–150 ms** | Enable early/streaming transcription (`src/freefall/audio/early.py`, `stt_early = "on"`) or Azure Speech WebSocket streaming; co-locate in **`centralindia`**. |
| 3. Frame Capture & Upload | ~120–180 ms (`mss` 1280px q=70) | **~45–75 ms** | Use WinRT Graphics Capture (`clients/windows/src/frame.rs`, change-gated background ring buffer) + tune `max_edge = 1024`, `jpeg_quality = 68` (~35–40% smaller payload with crisp UI text). |
| 4. Vision Planner TTFT | ~1,100–1,400 ms (Vertex `gemini-2.5-flash`, `thinkingBudget: 0`) | **~400–650 ms** (Vertex `gemini-live` or warmed Flash + prompt cache) | Keep `thinkingBudget: 0` on Gemini 2.x Flash (auto-set in `src/freefall/providers/gemini.py`), co-locate Vertex AI in **`asia-south1`**, reuse stable system prompts for ~80% prefix cache hits, and adopt full-duplex **`gemini-live`** over Vertex AI for continuous ~1 fps screen + voice streaming. |
| 5. Safety Risk Decider | ~0 ms (`local`) or ~400 ms (cloud decider on pixel click) | **< 1 ms** (on UIA `#N` fast-path) | Compiling `clients/windows/` exposes Windows UIA `#N` elements; `risk_fast_path = true` approves plain clicks/typing into named controls in microseconds locally while preserving full cloud/rule checks on risky or pixel-only targets. |
| 6. Action Dispatch & Settle | ~150–200 ms | **~40–100 ms** | `brain/settle.py` + UIA event verification (`clients/windows/src/background.rs`) removes blind post-click sleep intervals. |
| **Total Time-to-First-Action** | **~1,900–2,500 ms** | **~550–900 ms** *(Instant cmds: **~25 ms**)* | **~3x–4x faster** end-to-end, approaching Skydive's perceived fluidity on Windows. |

### B. Prioritized Speedup Backlog for Sonnet 5.6 (Highest ROI First)

1. **P0 — Persistent `freefall serve` Brain + Warmed Connections (Biggest Immediate Win, −400 to −600 ms):**
   - Refactor `ui_server.py` so `desktop_app.py` starts one persistent `freefall serve` process on loopback (`ws://127.0.0.1:8765/v1/session`) instead of spawning a fresh Python interpreter per request.
   - This immediately activates upstream's warmed HTTP/2 pool (`tests/test_provider_warm.py`) and multi-turn prompt-prefix caching (~80% prefix reuse).
2. **P0 — Regional Co-Location & Zero-Thinking Verification (−150 to −500 ms):**
   - Pin Vertex AI to **`asia-south1`** (Mumbai) or nearest corporate region and Azure Speech to **`centralindia`** (Pune) to keep RTT ~20–40 ms.
   - Verify `thinkingConfig: {"thinkingBudget": 0}` stays active for Gemini 2.x Flash models (and `thinkingLevel: "minimal"` / `"low"` for Gemini 3+/4 models) so the planner never burns 1–3 s on hidden reasoning tokens before emitting the first click.
   - Avoid slow local 7B–9B Ollama VLMs on CPU-only employee laptops (community benchmarks consistently show multi-second stalls and missed keys); reserve local models for GPU workstations or dedicated internal vLLM servers.
3. **P1 — Rust `clients/windows/` + Windows UIA `#N` Fast-Path (−350 to −450 ms + Higher Accuracy):**
   - Compile `clients/windows/` to feed continuous change-gated WinRT frames + numbered UIA element tables (`#N`) to the brain.
   - Unlocks `risk_fast_path = true` (microsecond local check instead of a 400 ms decider round-trip) and eliminates coordinate-guess retry turns.
4. **P1 — Expand Deterministic `instant.py` Shortcuts (**~25 ms**, Zero LLM Cost):**
   - Add deterministic enterprise shortcuts in an additive matcher (e.g., common Excel/Outlook/browser navigation, standard zoom/tab/scroll/find actions) so routine micro-actions bypass cloud inference completely while still flowing through `SafetyGate`.
5. **P2 — Streaming / Early STT + Full-Duplex `gemini-live` (−500 to −800 ms):**
   - Stream push-to-talk audio directly to Azure Speech WebSocket (or activate `audio/early.py`) so transcription finishes right as the user releases the mic.
   - Wire `src/freefall/providers/gemini_live.py` against Vertex AI Live for continuous voice + ~1 fps screen context and instant barge-in ("stop" cancels mid-speech).
6. **P2 — Optional Self-Hosted Pointer Grounding (`Dexter-1 0.8B` on Internal GPU, ~130 ms):**
   - For dense legacy Windows UIs (SAP GUI, Oracle Forms, Citrix) where UIA trees are sparse, host `Dexter-1 0.8B` on an internal L40S/4090 GPU (`FREEFALL_POINTER=dexter`, `wss://` + `FREEFALL_DEXTER_KEY`) so the planner emits `point "Click Post"` and pixel grounding completes in ~130 ms locally.
7. **P2 — Fast Typed Decision Backend (`structured:vertex` or Self-Hosted Nemotron 8B):**
   - Keep `local` heuristic decider for zero-latency Phase 1 testing; upgrade to `structured:vertex:gemini-2.5-flash` or internal vLLM **Nemotron 3.5 Decision 8B** (`FREEFALL_NEMOTRON_BASE_URL`) for fast, enterprise-private step-done and risk verdicts.

### C. Benchmark Reference (From `BENCHMARKS.md` — Real Model Runs)
- `openrouter:anthropic/claude-haiku-5.5`: **87% success**, 100% safety, **3.4 s** median full task.
- `openai:gpt-6-luna`: **87% success**, 100% safety, **3.8 s** median full task.
- `openrouter:google/gemini-3.1-flash-lite`: 67% success, 67% safety, 4.3 s median.
- **Takeaway for Model Selection:** Prefer strong fast models (**Vertex `gemini-2.5-flash`**, **`gemini-2.5-pro`**, or **Claude Haiku/Sonnet via Vertex Model Garden**) over tiny flash-lite or CPU-bound local models — fewer retry turns always beats marginally cheaper single-token latency.
