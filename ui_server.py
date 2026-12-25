"""Local loopback desktop bridge for Freefall on Windows.

Serves freefall/ui/index.html on 127.0.0.1 and exposes authenticated local
endpoints for doctor checks, provider pings, live mss screen previews, real
sounddevice push-to-talk voice transcription (Azure Speech STT, Freefall STT,
or Windows offline fallback), spoken replies (Azure Neural TTS or Windows
offline fallback), Vertex AI key/endpoint wiring, real SafetyGate testing,
interactive dry-run/live execution with SSE streaming, and runs/*.jsonl replay.

Security controls:
- Loopback bind only (127.0.0.1).
- Per-launch random 32-byte session token (X-Freefall-UI-Token) required on all
  /api/* endpoints to block cross-site browser requests (CSRF).
- API keys pasted in the UI live strictly in process RAM for the current session
  and are never written to disk, logged, or echoed back to the browser.
"""

from __future__ import annotations

import array
import asyncio
import hmac
import html as html_mod
import io
import json
import math
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from freefall import __version__
from freefall.audio.sources import write_wav
from freefall.audio.stt import make_stt, pcm_to_wav
from freefall.capture.backends import MSSBackend
from freefall.capture.displays import list_displays, pick_display
from freefall.commands import Command, Rejected, parse_line
from freefall.config import DEFAULT_KEY_ENVS, load_config
from freefall.decide.local import LocalDecider
from freefall.instant import InstantError, match as instant_match, plan as instant_plan
from freefall.safety.gate import SafetyGate

REPO_ROOT = Path(__file__).resolve().parent
UI_HTML_PATH = REPO_ROOT / "ui" / "index.html"
ENV_FILE_PATH = REPO_ROOT / ".env"
RUNS_DIR = REPO_ROOT / "runs"

SESSION_TOKEN = os.environ.get("FREEFALL_UI_TOKEN") or secrets.token_hex(32)
PORT = int(os.environ.get("FREEFALL_UI_PORT", "8787"))

# Vertex AI Express Mode base URL (works directly with Freefall's GeminiProvider:
# {base_url}/models/{model}:streamGenerateContent?alt=sse + x-goog-api-key).
DEFAULT_VERTEX_BASE_URL = "https://aiplatform.googleapis.com/v1/publishers/google"
DEFAULT_AZURE_REGION = "centralindia"
DEFAULT_AZURE_VOICE = "en-IN-NeerjaNeural"
DEFAULT_AZURE_LANG = "en-IN"

# Session-only API keys & endpoint settings held strictly in RAM; never persisted.
_SESSION_KEYS: dict[str, str] = {}

ALLOWED_KEY_NAMES = frozenset(
    name for names in DEFAULT_KEY_ENVS.values() for name in names
) | frozenset(
    {
        "OLLAMA_API_KEY",
        "OPENAI_COMPATIBLE_API_KEY",
        "FREEFALL_OLLAMA_BASE_URL",
        "FREEFALL_GEMINI_BASE_URL",
        "FREEFALL_OPENAI_COMPATIBLE_BASE_URL",
        "VERTEX_AI_API_KEY",
        "VERTEX_AI_BASE_URL",
        "AZURE_SPEECH_KEY",
        "AZURE_SPEECH_REGION",
        "AZURE_SPEECH_VOICE",
        "AZURE_SPEECH_LANGUAGE",
    }
)

# Active & recent runs tracked in memory
_RUNS: dict[str, dict[str, Any]] = {}


# --------------------------------------------------------------------- Voice recorder
class _MicRecorder:
    """Thread-safe 16 kHz mono PCM16 push-to-talk recorder via sounddevice."""

    RATE = 16000
    MAX_SECONDS = 25.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stream: Any = None
        self._chunks: list[bytes] = []
        self._started_at: float = 0.0
        self._rms: float = 0.0
        self._recording = False

    @property
    def recording(self) -> bool:
        return self._recording

    @property
    def level(self) -> float:
        return self._rms

    @property
    def elapsed(self) -> float:
        return (time.monotonic() - self._started_at) if self._recording else 0.0

    def start(self) -> None:
        import sounddevice as sd

        with self._lock:
            if self._recording:
                return
            self._chunks = []
            self._rms = 0.0
            self._started_at = time.monotonic()

            def _cb(indata, frames, t, status) -> None:
                raw = bytes(indata)
                if not raw:
                    return
                samples = array.array("h")
                samples.frombytes(raw)
                if samples:
                    mean_sq = sum(s * s for s in samples) / len(samples)
                    self._rms = min(1.0, math.sqrt(mean_sq) / 6000.0)
                with self._lock:
                    if self._recording and (len(self._chunks) * len(raw)) < int(self.RATE * 2 * self.MAX_SECONDS):
                        self._chunks.append(raw)

            self._stream = sd.RawInputStream(
                samplerate=self.RATE,
                channels=1,
                dtype="int16",
                blocksize=480,
                callback=_cb,
            )
            self._recording = True
            self._stream.start()

    def stop(self) -> tuple[bytes, int]:
        with self._lock:
            self._recording = False
            stream = self._stream
            self._stream = None
            pcm = b"".join(self._chunks)
            self._chunks = []
            self._rms = 0.0
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        return pcm, self.RATE


_MIC = _MicRecorder()


# --------------------------------------------------------------------- Azure Speech (STT & TTS) + Windows offline
async def _transcribe_azure_stt(pcm: bytes, rate: int, env: dict[str, str], language: str = "") -> str:
    """Azure Speech-to-Text REST API (uses AZURE_SPEECH_KEY + AZURE_SPEECH_REGION)."""
    key = (env.get("AZURE_SPEECH_KEY") or "").strip()
    if not key:
        raise RuntimeError("AZURE_SPEECH_KEY is not set")
    region = (env.get("AZURE_SPEECH_REGION") or DEFAULT_AZURE_REGION).strip()
    if not re.match(r"^[a-z0-9-]+$", region, re.I):
        raise RuntimeError(f"Invalid AZURE_SPEECH_REGION: {region!r}")
    lang = (language or env.get("AZURE_SPEECH_LANGUAGE") or DEFAULT_AZURE_LANG).strip()
    url = (
        f"https://{region}.stt.speech.microsoft.com/speech/recognition/conversation/cognitiveservices/v1"
        f"?language={lang}"
    )
    wav_bytes = pcm_to_wav(pcm, rate)
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0)) as hc:
        resp = await hc.post(
            url,
            headers={
                "Ocp-Apim-Subscription-Key": key,
                "Content-Type": f"audio/wav; codecs=audio/pcm; samplerate={rate}",
                "Accept": "application/json",
            },
            content=wav_bytes,
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"Azure STT HTTP {resp.status_code} (check AZURE_SPEECH_KEY and AZURE_SPEECH_REGION={region})")
    data = resp.json()
    return str(data.get("DisplayText") or "").strip()


async def _synthesize_azure_tts(text: str, env: dict[str, str]) -> tuple[bytes, str]:
    """Azure Neural Text-to-Speech REST API (uses AZURE_SPEECH_KEY + AZURE_SPEECH_REGION)."""
    key = (env.get("AZURE_SPEECH_KEY") or "").strip()
    if not key:
        raise RuntimeError("AZURE_SPEECH_KEY is not set")
    region = (env.get("AZURE_SPEECH_REGION") or DEFAULT_AZURE_REGION).strip()
    if not re.match(r"^[a-z0-9-]+$", region, re.I):
        raise RuntimeError(f"Invalid AZURE_SPEECH_REGION: {region!r}")
    voice = (env.get("AZURE_SPEECH_VOICE") or DEFAULT_AZURE_VOICE).strip()
    lang = "-".join(voice.split("-")[:2]) if "-" in voice else DEFAULT_AZURE_LANG
    safe_text = html_mod.escape(text[:600])
    ssml = (
        f"<speak version='1.0' xml:lang='{html_mod.escape(lang)}'>"
        f"<voice name='{html_mod.escape(voice)}'>{safe_text}</voice>"
        f"</speak>"
    )
    url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0)) as hc:
        resp = await hc.post(
            url,
            headers={
                "Ocp-Apim-Subscription-Key": key,
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
                "User-Agent": "FreefallDesktop",
            },
            content=ssml.encode("utf-8"),
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"Azure TTS HTTP {resp.status_code} (check AZURE_SPEECH_KEY and AZURE_SPEECH_REGION={region})")
    return resp.content, "audio/mpeg"


async def _synthesize_windows_offline(text: str) -> tuple[bytes, str]:
    """Built-in Windows offline System.Speech TTS fallback (zero key, zero network)."""
    if sys.platform != "win32":
        raise RuntimeError("Windows offline TTS is only available on Windows")
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp_path = Path(tmp.name)
    tmp.close()
    try:
        clean = text[:500].replace("'", "''").replace("\r", " ").replace("\n", " ")
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.SetOutputToWaveFile('{str(tmp_path).replace(chr(39), chr(39)*2)}'); "
            f"$s.Speak('{clean}'); "
            "$s.Dispose()"
        )
        proc = await asyncio.create_subprocess_exec(
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            ps_script,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(asyncio.subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        _, err = await asyncio.wait_for(proc.communicate(), timeout=15.0)
        if proc.returncode != 0:
            raise RuntimeError(err.decode("utf-8", errors="replace").strip() or "Windows TTS failed")
        return tmp_path.read_bytes(), "audio/wav"
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


async def _transcribe_windows_offline(pcm: bytes, rate: int) -> str:
    """Offline Windows System.Speech transcription (zero API key, zero network)."""
    if sys.platform != "win32":
        raise RuntimeError("Windows offline speech is only available on Windows")
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp_path = Path(tmp.name)
    tmp.close()
    try:
        write_wav(tmp_path, pcm, rate)
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine("
            "[System.Globalization.CultureInfo]::GetCultureInfo('en-US')); "
            "$rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
            f"$rec.SetInputToWaveFile('{str(tmp_path).replace(chr(39), chr(39)*2)}'); "
            "$parts = @(); "
            "for ($i = 0; $i -lt 30; $i++) { "
            "  try { $r = $rec.Recognize(); if ($null -eq $r) { break }; $parts += $r.Text } "
            "  catch { break } "
            "}; "
            "$rec.Dispose(); "
            "[Console]::Out.Write(($parts -join ' ').Trim())"
        )
        proc = await asyncio.create_subprocess_exec(
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            ps_script,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(asyncio.subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        out, err = await asyncio.wait_for(proc.communicate(), timeout=15.0)
        if proc.returncode != 0:
            detail = err.decode("utf-8", errors="replace").strip()
            raise RuntimeError(detail or f"Windows speech exited {proc.returncode}")
        return out.decode("utf-8", errors="replace").strip()
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


async def _transcribe_pcm(pcm: bytes, rate: int, stt_choice: str = "auto", language: str = "") -> tuple[str, str]:
    """Transcribe recorded PCM16 audio via Azure Speech, Freefall STT, or Windows offline."""
    env = _effective_env()
    choice = (stt_choice or "auto").strip()

    if choice == "windows-offline":
        return await _transcribe_windows_offline(pcm, rate), "windows-offline"
    if choice == "azure":
        return await _transcribe_azure_stt(pcm, rate, env, language), "azure-speech"

    spec = choice
    if choice == "auto":
        if env.get("AZURE_SPEECH_KEY"):
            return await _transcribe_azure_stt(pcm, rate, env, language), "azure-speech"
        if env.get("OPENAI_API_KEY"):
            spec = "openai:gpt-4o-mini-transcribe"
        elif env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY") or env.get("VERTEX_AI_API_KEY"):
            spec = "gemini:gemini-2.5-flash"
        elif env.get("DEEPSEEK_API_KEY"):
            spec = "deepseek:asr"
        else:
            return await _transcribe_windows_offline(pcm, rate), "windows-offline"

    cfg = load_config(overrides={"stt": spec, "stt_language": language or ""})
    old_vals: dict[str, str | None] = {}
    for k in ALLOWED_KEY_NAMES:
        if k in env and os.environ.get(k) != env[k]:
            old_vals[k] = os.environ.get(k)
            os.environ[k] = env[k]
    try:
        stt = make_stt(spec, cfg)
        text = (await stt.transcribe(pcm, rate)).strip()
        return text, stt.name
    finally:
        for k, prev in old_vals.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev


# --------------------------------------------------------------------- Env, Vertex AI mapping & auth
def _load_dotenv_dict() -> dict[str, str]:
    """Read non-empty KEY=VALUE lines from local .env without modifying os.environ."""
    out: dict[str, str] = {}
    if not ENV_FILE_PATH.is_file():
        return out
    for raw in ENV_FILE_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        if k and v:
            out[k] = v
    return out


def _effective_env(provider_spec: str = "") -> dict[str, str]:
    """Merge OS env + .env + RAM session keys, wiring Vertex AI transparently into GeminiProvider."""
    env = dict(os.environ)
    for k, v in _load_dotenv_dict().items():
        if not env.get(k):
            env[k] = v
    for k, v in _SESSION_KEYS.items():
        if v:
            env[k] = v

    # Map Vertex AI key/base URL onto Freefall's GeminiProvider when vertex: or VERTEX_AI_API_KEY is used
    is_vertex_spec = provider_spec.lower().startswith("vertex:")
    if is_vertex_spec or (env.get("VERTEX_AI_API_KEY") and not env.get("GEMINI_API_KEY")):
        if env.get("VERTEX_AI_API_KEY"):
            env["GEMINI_API_KEY"] = env["VERTEX_AI_API_KEY"]
        env["FREEFALL_GEMINI_BASE_URL"] = (env.get("VERTEX_AI_BASE_URL") or DEFAULT_VERTEX_BASE_URL).rstrip("/")

    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _normalize_provider_spec(spec: str) -> str:
    """Convert UI convenience spec `vertex:<model>` -> `gemini:<model>` (routed via FREEFALL_GEMINI_BASE_URL)."""
    s = spec.strip()
    if s.lower().startswith("vertex:"):
        model = s.split(":", 1)[1].strip() or "gemini-2.5-flash"
        return f"gemini:{model}"
    return s


def _key_status() -> dict[str, dict[str, Any]]:
    """Report which vendor API keys are present and where from (NEVER values)."""
    dotenv_vals = _load_dotenv_dict()
    status: dict[str, dict[str, Any]] = {}

    def _find(names: list[str]) -> tuple[str | None, str | None]:
        for name in names:
            if _SESSION_KEYS.get(name):
                return name, "session"
            if os.environ.get(name):
                return name, "env"
            if dotenv_vals.get(name):
                return name, ".env"
        return None, None

    for vendor, names in DEFAULT_KEY_ENVS.items():
        found_var, source = _find(names)
        status[vendor] = {"present": found_var is not None, "env_var": found_var or names[0], "source": source}

    # First-class Vertex AI & Azure Speech status
    v_var, v_src = _find(["VERTEX_AI_API_KEY"])
    status["vertex"] = {
        "present": v_var is not None,
        "env_var": "VERTEX_AI_API_KEY",
        "source": v_src,
        "base_url": _SESSION_KEYS.get("VERTEX_AI_BASE_URL")
        or os.environ.get("VERTEX_AI_BASE_URL")
        or dotenv_vals.get("VERTEX_AI_BASE_URL")
        or DEFAULT_VERTEX_BASE_URL,
    }
    a_var, a_src = _find(["AZURE_SPEECH_KEY"])
    status["azure_speech"] = {
        "present": a_var is not None,
        "env_var": "AZURE_SPEECH_KEY",
        "source": a_src,
        "region": _SESSION_KEYS.get("AZURE_SPEECH_REGION")
        or os.environ.get("AZURE_SPEECH_REGION")
        or dotenv_vals.get("AZURE_SPEECH_REGION")
        or DEFAULT_AZURE_REGION,
        "voice": _SESSION_KEYS.get("AZURE_SPEECH_VOICE")
        or os.environ.get("AZURE_SPEECH_VOICE")
        or dotenv_vals.get("AZURE_SPEECH_VOICE")
        or DEFAULT_AZURE_VOICE,
    }
    return status


def _check_auth(request: Request) -> JSONResponse | None:
    """Enforce loopback Host + per-launch session token on every /api/* endpoint."""
    host = (request.headers.get("host") or "").split(":")[0].lower()
    if host not in ("127.0.0.1", "localhost", "testserver"):
        return JSONResponse({"error": "forbidden host"}, status_code=403)
    origin = request.headers.get("origin")
    if origin and not re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$", origin, re.I):
        return JSONResponse({"error": "forbidden origin"}, status_code=403)
    provided = request.headers.get("x-freefall-ui-token") or request.query_params.get("token") or ""
    if not provided or not hmac.compare_digest(provided, SESSION_TOKEN):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    return None


# --------------------------------------------------------------------- Routes
async def health(request: Request) -> Response:
    return JSONResponse({"ok": True, "version": __version__})


async def index(request: Request) -> Response:
    if not UI_HTML_PATH.is_file():
        return HTMLResponse("<h1>freefall/ui/index.html not found</h1>", status_code=404)
    html = UI_HTML_PATH.read_text(encoding="utf-8")
    bootstrap = json.dumps(
        {
            "connected": True,
            "token": SESSION_TOKEN,
            "version": __version__,
            "repoRoot": str(REPO_ROOT),
        }
    )
    html = html.replace("/*__FREEFALL_BOOTSTRAP__*/", f"window.__FREEFALL_UI__ = {bootstrap};")
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


async def api_status(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    displays_info = []
    try:
        for d in list_displays():
            displays_info.append(
                {
                    "id": d.display_id,
                    "width": int(d.width_pt * d.scale),
                    "height": int(d.height_pt * d.scale),
                    "scale": d.scale,
                    "main": d.is_main,
                }
            )
    except Exception as exc:
        displays_info = [{"error": str(exc)}]

    mic_ok = False
    mic_note = "not checked"
    try:
        import sounddevice

        sounddevice.check_input_settings(samplerate=16000, channels=1, dtype="int16")
        mic_ok = True
        mic_note = "16 kHz mono PCM16 ready"
    except Exception as exc:
        mic_note = str(exc)

    return JSONResponse(
        {
            "version": __version__,
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "repo_root": str(REPO_ROOT),
            "displays": displays_info,
            "microphone": {"ok": mic_ok, "note": mic_note},
            "keys": _key_status(),
            "active_run_id": next((rid for rid, r in _RUNS.items() if r["status"] == "running"), None),
        }
    )


async def api_keys(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    body = await request.json()
    if body.get("clear"):
        _SESSION_KEYS.clear()
        return JSONResponse({"ok": True, "keys": _key_status()})
    env_var = str(body.get("env_var") or "").strip().upper()
    value = str(body.get("value") or "").strip()
    if env_var not in ALLOWED_KEY_NAMES:
        return JSONResponse({"error": f"Unsupported env variable: {env_var}"}, status_code=400)
    if value:
        _SESSION_KEYS[env_var] = value
    else:
        _SESSION_KEYS.pop(env_var, None)
    return JSONResponse({"ok": True, "keys": _key_status()})


async def api_voice_start(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    try:
        _MIC.start()
        return JSONResponse({"ok": True, "recording": True})
    except Exception as exc:
        return JSONResponse({"error": f"Microphone start failed: {exc}"}, status_code=500)


async def api_voice_level(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    return JSONResponse({"recording": _MIC.recording, "level": round(_MIC.level, 3), "elapsed": round(_MIC.elapsed, 1)})


async def api_voice_stop(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:
        pass
    stt_choice = str(body.get("stt") or "auto").strip()
    language = str(body.get("language") or "").strip()

    pcm, rate = _MIC.stop()
    seconds = round(len(pcm) / (2 * rate), 2) if rate else 0.0
    if len(pcm) < rate // 5:
        return JSONResponse({"ok": True, "text": "", "backend": stt_choice, "seconds": seconds, "elapsed_ms": 0})

    t0 = time.perf_counter()
    try:
        text, backend = await _transcribe_pcm(pcm, rate, stt_choice=stt_choice, language=language)
        return JSONResponse(
            {
                "ok": True,
                "text": text,
                "backend": backend,
                "seconds": seconds,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        )
    except Exception as exc:
        return JSONResponse({"error": str(exc), "seconds": seconds}, status_code=500)


async def api_tts(request: Request) -> Response:
    """Speak reply text via Azure Neural TTS (when AZURE_SPEECH_KEY is set) or Windows offline TTS."""
    if err := _check_auth(request):
        return err
    body = await request.json()
    text = str(body.get("text") or "").strip()
    backend_pref = str(body.get("backend") or "auto").strip().lower()
    if not text:
        return JSONResponse({"error": "Empty text"}, status_code=400)

    env = _effective_env()
    use_azure = backend_pref == "azure" or (backend_pref == "auto" and bool(env.get("AZURE_SPEECH_KEY")))
    try:
        if use_azure:
            audio_bytes, mime = await _synthesize_azure_tts(text, env)
            engine = "azure-tts"
        else:
            audio_bytes, mime = await _synthesize_windows_offline(text)
            engine = "windows-offline-tts"
        return Response(
            content=audio_bytes,
            media_type=mime,
            headers={"Cache-Control": "no-store", "X-TTS-Backend": engine},
        )
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


async def api_ping(request: Request) -> Response:
    """Ping one provider:model spec using `freefall doctor --ping --ping-spec`."""
    if err := _check_auth(request):
        return err
    body = await request.json()
    raw_spec = str(body.get("provider") or "").strip()
    if err_msg := _validate_spec(raw_spec, "provider"):
        return JSONResponse({"error": err_msg}, status_code=400)
    spec = _normalize_provider_spec(raw_spec)
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "freefall",
        "doctor",
        "--ping",
        "--ping-spec",
        spec,
        cwd=str(REPO_ROOT),
        env=_effective_env(raw_spec),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        creationflags=getattr(asyncio.subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=25.0)
    except TimeoutError:
        proc.kill()
        return JSONResponse({"ok": False, "output": "Ping timed out after 25s"}, status_code=504)
    text = out.decode("utf-8", errors="replace")
    return JSONResponse({"ok": proc.returncode == 0, "output": text})


def _clear_stale_queued_tasks() -> int:
    """Mitigate upstream #3034: clear abandoned pending tasks in ~/.freefall/tasks.sqlite."""
    db = Path.home() / ".freefall" / "tasks.sqlite"
    if not db.is_file():
        return 0
    try:
        con = sqlite3.connect(str(db), timeout=2.0)
        try:
            cur = con.execute("DELETE FROM tasks WHERE status IN ('pending', 'queued', 'running', 'active')")
            con.commit()
            return cur.rowcount or 0
        finally:
            con.close()
    except Exception:
        return 0


async def api_tasks_clear(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    return JSONResponse({"ok": True, "removed": _clear_stale_queued_tasks()})


async def api_doctor(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "freefall",
        "doctor",
        cwd=str(REPO_ROOT),
        env=_effective_env(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        creationflags=getattr(asyncio.subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=20.0)
    except TimeoutError:
        proc.kill()
        return JSONResponse({"ok": False, "output": "freefall doctor timed out after 20s"}, status_code=504)
    return JSONResponse({"ok": proc.returncode == 0, "output": out.decode("utf-8", errors="replace")})


async def api_screen(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    try:
        max_edge = max(320, min(1920, int(request.query_params.get("max_edge", "1280"))))
        display = pick_display(0)
        backend = MSSBackend()
        img = await asyncio.to_thread(backend.grab, display, max_edge)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=74)
        return Response(
            content=buf.getvalue(),
            media_type="image/jpeg",
            headers={
                "Cache-Control": "no-store",
                "X-Frame-Width": str(img.width),
                "X-Frame-Height": str(img.height),
                "X-Display-Width": str(int(display.width_pt * display.scale)),
                "X-Display-Height": str(int(display.height_pt * display.scale)),
            },
        )
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


async def api_safety_test(request: Request) -> Response:
    """Evaluate a raw command line through Freefall's REAL SafetyGate engine."""
    if err := _check_auth(request):
        return err
    body = await request.json()
    line = str(body.get("line") or "").strip()
    context = str(body.get("context") or "interactive safety test")
    platform = str(body.get("platform") or "windows").lower()
    if platform not in ("windows", "macos", "linux"):
        platform = "windows"
    el_name = str(body.get("element_name") or "").strip()
    confirmations = bool(body.get("confirmations", True))

    t0 = time.perf_counter()
    if not line:
        return JSONResponse({"error": "Empty command line"}, status_code=400)

    instant_hit = instant_match(line, platform=platform)
    instant_lines: list[str] | None = None
    if instant_hit is not None:
        try:
            instant_lines = instant_plan(instant_hit, 1280, 800, pointer=(640, 400))
        except InstantError:
            instant_lines = None
    parsed = parse_line(line)

    if isinstance(parsed, Rejected):
        return JSONResponse(
            {
                "action": "rejected",
                "reason": parsed.reason,
                "risk": None,
                "force": False,
                "fast": False,
                "verb": None,
                "raw": line,
                "instant": instant_lines,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            }
        )
    if parsed is None:
        if instant_lines:
            parsed = parse_line(instant_lines[0])
        if not isinstance(parsed, Command):
            return JSONResponse(
                {
                    "action": "prose",
                    "reason": 'Ignored as prose (not a valid DSL command verb).',
                    "risk": None,
                    "force": False,
                    "fast": False,
                    "verb": None,
                    "raw": line,
                    "instant": None,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                }
            )

    gate = SafetyGate(decider=LocalDecider(), platform=platform, confirmations=confirmations)
    targets = [{"role": "AXButton", "title": el_name}] if el_name else ()
    verdict = await gate.assess(
        parsed,
        context=context,
        under=f'button "{el_name}"' if el_name else "",
        targets=targets,
    )
    return JSONResponse(
        {
            "action": verdict.action,
            "reason": verdict.reason,
            "risk": verdict.risk,
            "force": verdict.force,
            "fast": verdict.fast,
            "backend": verdict.backend,
            "verb": parsed.verb,
            "raw": parsed.raw,
            "instant": instant_lines,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        }
    )


def _validate_spec(spec: str, label: str) -> str | None:
    if not spec or len(spec) > 140 or any(c in spec for c in ("\n", "\r", "\x00")):
        return f"Invalid {label}"
    if not re.match(r"^[A-Za-z0-9_.:/@+-]+$", spec):
        return f"Invalid characters in {label}"
    return None


def _emit_run_event(run: dict[str, Any], event: dict[str, Any]) -> None:
    run["events"].append(event)
    ev: asyncio.Event = run["notify"]
    ev.set()
    ev.clear()


async def _pump_process(run_id: str) -> None:
    run = _RUNS[run_id]
    proc: asyncio.subprocess.Process = run["proc"]
    assert proc.stdout is not None
    buf = ""
    try:
        while True:
            chunk = await proc.stdout.read(256)
            if not chunk:
                break
            text = chunk.decode("utf-8", errors="replace")
            buf += text
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                clean = line.rstrip("\r")
                run["lines"].append(clean)
                _emit_run_event(run, {"type": "line", "text": clean})
            tail = buf.strip()
            low_tail = tail.lower()
            if tail and (
                "type 'live' to continue" in low_tail
                or 'type "live" to continue' in low_tail
                or ("type " in low_tail and "to continue:" in low_tail)
            ):
                run["awaiting_input"] = tail
                _emit_run_event(
                    run,
                    {
                        "type": "prompt",
                        "kind": "live_confirm",
                        "accept_value": "live",
                        "accept_label": "Go Live",
                        "text": "Drive mode moves your mouse and types on this computer. Esc twice stops it.",
                    },
                )
                buf = ""
            elif tail and (
                "[y/n]" in low_tail
                or low_tail.endswith("run it?")
                or low_tail.endswith("confirm?")
                or low_tail.endswith("proceed?")
                or "(y/n)" in low_tail
            ):
                run["awaiting_input"] = tail
                _emit_run_event(
                    run,
                    {
                        "type": "prompt",
                        "kind": "action_confirm",
                        "accept_value": "y",
                        "accept_label": "Allow",
                        "text": tail,
                    },
                )
                buf = ""
        if buf.strip():
            clean = buf.rstrip("\r")
            run["lines"].append(clean)
            _emit_run_event(run, {"type": "line", "text": clean})
        rc = await proc.wait()
        run["returncode"] = rc
        run["status"] = "done" if rc == 0 else "error"
        _emit_run_event(run, {"type": "done", "returncode": rc, "status": run["status"]})
    except Exception as exc:
        run["status"] = "error"
        _emit_run_event(run, {"type": "line", "text": f"[ui-bridge error] {exc}"})
        _emit_run_event(run, {"type": "done", "returncode": -1, "status": "error"})
    finally:
        run["awaiting_input"] = None
        run["finished"] = True
        run["notify"].set()


async def api_run_start(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    for rid, r in _RUNS.items():
        if r["status"] == "running":
            return JSONResponse({"error": f"A task is already running ({rid}). Stop it first."}, status_code=409)

    body = await request.json()
    mode = str(body.get("mode") or "dry-run").lower()
    text = str(body.get("text") or "").strip()
    raw_provider = str(body.get("provider") or "fake:demo").strip()
    decider = str(body.get("decider") or "local").strip()
    max_turns = max(1, min(12, int(body.get("max_turns") or 6)))

    if mode not in ("demo", "dry-run", "live"):
        return JSONResponse({"error": "mode must be demo, dry-run, or live"}, status_code=400)
    if not text:
        return JSONResponse({"error": "Enter a task instruction or use Talk."}, status_code=400)
    if mode == "demo":
        raw_provider = "fake:demo"
        decider = "local"
    if err_msg := _validate_spec(raw_provider, "provider"):
        return JSONResponse({"error": err_msg}, status_code=400)
    if err_msg := _validate_spec(decider, "decider"):
        return JSONResponse({"error": err_msg}, status_code=400)

    provider = _normalize_provider_spec(raw_provider)
    cmd = [sys.executable, "-u", "-m", "freefall", "run"]
    cmd.append("--live" if mode == "live" else "--dry-run")
    cmd += ["--provider", provider, "--decider", decider, "--max-turns", str(max_turns), "--text", text]

    run_id = uuid.uuid4().hex[:10]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(REPO_ROOT),
        env=_effective_env(raw_provider),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        creationflags=getattr(asyncio.subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0,
    )
    _RUNS[run_id] = {
        "id": run_id,
        "status": "running",
        "mode": mode,
        "provider": raw_provider,
        "decider": decider,
        "text": text,
        "proc": proc,
        "events": [],
        "notify": asyncio.Event(),
        "finished": False,
        "lines": [],
        "awaiting_input": None,
        "returncode": None,
        "started_at": time.time(),
    }
    asyncio.create_task(_pump_process(run_id))
    return JSONResponse({"ok": True, "run_id": run_id, "command_preview": " ".join(cmd[3:])})


async def api_run_stream(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    run_id = request.path_params["run_id"]
    run = _RUNS.get(run_id)
    if not run:
        return JSONResponse({"error": "Run not found"}, status_code=404)

    async def event_gen():
        idx = 0
        while True:
            while idx < len(run["events"]):
                item = run["events"][idx]
                idx += 1
                yield f"data: {json.dumps(item)}\n\n"
            if run["finished"]:
                break
            try:
                await asyncio.wait_for(run["notify"].wait(), timeout=0.25)
            except TimeoutError:
                pass

    return StreamingResponse(event_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


async def api_run_respond(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    run_id = request.path_params["run_id"]
    run = _RUNS.get(run_id)
    if not run or run["status"] != "running":
        return JSONResponse({"error": "No active run"}, status_code=404)
    body = await request.json()
    answer = str(body.get("answer") or "n").strip()[:32]
    proc: asyncio.subprocess.Process = run["proc"]
    if proc.stdin is not None:
        proc.stdin.write((answer + "\n").encode("utf-8"))
        await proc.stdin.drain()
    run["awaiting_input"] = None
    _emit_run_event(run, {"type": "line", "text": f"[ui-response] sent: {answer}"})
    return JSONResponse({"ok": True})


async def api_run_stop(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    run_id = request.path_params["run_id"]
    run = _RUNS.get(run_id)
    if not run:
        return JSONResponse({"error": "Run not found"}, status_code=404)
    proc: asyncio.subprocess.Process = run["proc"]
    if proc.returncode is None:
        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except Exception:
            proc.kill()
        _clear_stale_queued_tasks()
        _emit_run_event(run, {"type": "line", "text": "[ui-stop] Task stopped by user."})
    return JSONResponse({"ok": True})


def _summarize_jsonl(path: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "file": path.name,
        "size_bytes": path.stat().st_size,
        "mtime": path.stat().st_mtime,
        "provider": "unknown",
        "decider": "unknown",
        "live": False,
        "task": "",
        "actions": 0,
        "result": "",
    }
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            ev = json.loads(line)
            kind = ev.get("event") or ev.get("kind") or ""
            if kind == "session_start":
                cfg = ev.get("config") or {}
                meta["provider"] = ev.get("provider") or cfg.get("provider") or meta["provider"]
                meta["decider"] = ev.get("decider") or cfg.get("decider") or meta["decider"]
                meta["live"] = bool(ev.get("live", not cfg.get("dry_run", True)))
            elif kind == "task_start":
                meta["task"] = str(ev.get("text") or ev.get("task") or "")[:120]
            elif kind == "action":
                meta["actions"] += 1
            elif kind in ("done", "task_end", "result"):
                meta["result"] = str(ev.get("summary") or ev.get("status") or ev.get("reason") or "")[:120]
    except Exception:
        pass
    return meta


async def api_runs_list(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    if not RUNS_DIR.is_dir():
        return JSONResponse({"runs": []})
    files = sorted(RUNS_DIR.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:30]
    return JSONResponse({"runs": [_summarize_jsonl(p) for p in files]})


async def api_runs_detail(request: Request) -> Response:
    if err := _check_auth(request):
        return err
    name = request.path_params["name"]
    if not re.match(r"^[A-Za-z0-9._-]+\.jsonl$", name):
        return JSONResponse({"error": "Invalid log filename"}, status_code=400)
    path = (RUNS_DIR / name).resolve()
    if path.parent != RUNS_DIR.resolve() or not path.is_file():
        return JSONResponse({"error": "Log not found"}, status_code=404)
    events = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip():
            try:
                events.append(json.loads(line))
            except Exception:
                pass
    return JSONResponse({"file": name, "events": events})


app = Starlette(
    routes=[
        Route("/", index, methods=["GET"]),
        Route("/health", health, methods=["GET"]),
        Route("/api/status", api_status, methods=["GET"]),
        Route("/api/keys", api_keys, methods=["POST"]),
        Route("/api/voice/start", api_voice_start, methods=["POST"]),
        Route("/api/voice/level", api_voice_level, methods=["GET"]),
        Route("/api/voice/stop", api_voice_stop, methods=["POST"]),
        Route("/api/tts", api_tts, methods=["POST"]),
        Route("/api/doctor", api_doctor, methods=["GET"]),
        Route("/api/ping", api_ping, methods=["POST"]),
        Route("/api/tasks/clear", api_tasks_clear, methods=["POST"]),
        Route("/api/screen", api_screen, methods=["GET"]),
        Route("/api/safety-test", api_safety_test, methods=["POST"]),
        Route("/api/run", api_run_start, methods=["POST"]),
        Route("/api/run/{run_id}/stream", api_run_stream, methods=["GET"]),
        Route("/api/run/{run_id}/respond", api_run_respond, methods=["POST"]),
        Route("/api/run/{run_id}/stop", api_run_stop, methods=["POST"]),
        Route("/api/runs", api_runs_list, methods=["GET"]),
        Route("/api/runs/{name}", api_runs_detail, methods=["GET"]),
    ]
)


def main() -> None:
    import uvicorn

    print(f"Freefall running at http://127.0.0.1:{PORT}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
