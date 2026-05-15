#
# Copyright (c) 2024-2026, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#
"""MindExpander Voice Spaceship.

A Docker-ready Pipecat + SmallWebRTC voice-chat station with:
- Browser mic/speaker WebRTC frontend.
- Qwen/OpenAI-compatible ASR lane.
- User/MindExpander Qwen3-TTS 1.7B quality voice lane.
- OpenAI-compatible LLM endpoint lane.
- Warm-up/cool-down/control endpoints for staged operation.
- VAD controls with FireRedVAD intent and safe Silero fallback.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
import wave
from dataclasses import asdict
from pathlib import Path
from typing import Any

import aiohttp
import uvicorn
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from pipecat_ai_small_webrtc_prebuilt.frontend import SmallWebRTCPrebuiltUI

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.openai.stt import OpenAISTTService
from pipecat.services.openai.tts import OpenAITTSService
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import IceServer, SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
LOG_FILE = Path(os.getenv("VOICE_SPACESHIP_LOG", "/tmp/mindexpander_pipecat.log"))
load_dotenv(ROOT / ".env", override=False)
load_dotenv(override=False)

logger.add(str(LOG_FILE), rotation="5 MB", retention=3, enqueue=True, level="INFO")

app = FastAPI(title="MindExpander Voice Spaceship", version="0.1.0")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.mount("/client", SmallWebRTCPrebuiltUI)
pcs_map: dict[str, SmallWebRTCConnection] = {}
state: dict[str, Any] = {
    "booted_at": time.time(),
    "calls_started": 0,
    "active_peer_connections": 0,
    "last_warmup": {},
    "vad": {},
}


def env(name: str, default: str | None = None) -> str:
    value = os.getenv(name, default)
    if value is None or value == "":
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def config(redact: bool = True) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "asr_base_url": os.getenv("QWEN_ASR_BASE_URL", ""),
        "asr_model": os.getenv("QWEN_ASR_MODEL", "Qwen/Qwen3-ASR-0.6B"),
        "tts_base_url": os.getenv("QWEN_TTS_BASE_URL", os.getenv("MINDEXPANDER_TTS_BASE_URL", "")),
        "tts_model": os.getenv("QWEN_TTS_MODEL", "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"),
        "tts_voice": os.getenv("QWEN_TTS_VOICE", "mindexpander"),
        "llm_base_url": os.getenv("LLM_BASE_URL", os.getenv("MIND_FORGE_BASE_URL", "")),
        "llm_model": os.getenv("LLM_MODEL", "deepseek-chat"),
        "vad_provider": os.getenv("VAD_PROVIDER", "firered-silero-fallback"),
        "vad_confidence": env_float("VAD_CONFIDENCE", 0.72),
        "vad_start_secs": env_float("VAD_START_SECS", 0.16),
        "vad_stop_secs": env_float("VAD_STOP_SECS", 0.40),
        "vad_min_volume": env_float("VAD_MIN_VOLUME", 0.50),
        "hostinger_vm_id": os.getenv("HOSTINGER_VM_ID", ""),
        "public_base_url": os.getenv("PUBLIC_BASE_URL", ""),
        "log_file": str(LOG_FILE),
    }
    if redact:
        for key in ["asr_base_url", "tts_base_url", "llm_base_url"]:
            value = str(cfg.get(key) or "")
            if value:
                cfg[key] = value.split("/v1")[0] + "/..." if "/v1" in value else "configured"
    return cfg


def vad_analyzer() -> SileroVADAnalyzer:
    """Return Pipecat VAD analyzer.

    The control plane accepts `VAD_PROVIDER=firered` because the desired lane is
    FireRedVAD. Pipecat does not currently ship a FireRedVAD analyzer in-tree, so
    this station uses Silero unless a future FireRed adapter is added. The status
    endpoint reports this honestly.
    """
    params = VADParams(
        confidence=env_float("VAD_CONFIDENCE", 0.72),
        start_secs=env_float("VAD_START_SECS", 0.16),
        stop_secs=env_float("VAD_STOP_SECS", 0.40),
        min_volume=env_float("VAD_MIN_VOLUME", 0.50),
    )
    provider = os.getenv("VAD_PROVIDER", "firered-silero-fallback")
    state["vad"] = {
        "requested_provider": provider,
        "active_provider": "silero",
        "params": asdict(params),
        "note": "FireRedVAD requested; Silero active until FireRed adapter/model is wired.",
    }
    return SileroVADAnalyzer(params=params)


def ice_servers() -> list[Any]:
    urls = os.getenv("ICE_SERVER_URLS", "stun:stun.l.google.com:19302").split(",")
    return [IceServer(urls=url.strip()) for url in urls if url.strip()]


def system_prompt() -> str:
    return os.getenv(
        "SYSTEM_PROMPT",
        "You are MindExpander's realtime voice agent: cosmic, useful, fast, "
        "and radio-host smooth. Keep spoken answers concise. No markdown, no bullets, "
        "no long monologues unless the user asks. If a control or deployment step is risky, "
        "say the exact green-light you need.",
    )


def _blank_wav(path: Path, seconds: float = 0.4, sample_rate: int = 16000) -> None:
    frames = int(seconds * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames)


async def http_probe(method: str, url: str, *, headers: dict | None = None, **kwargs) -> dict[str, Any]:
    started = time.time()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
            async with session.request(method, url, headers=headers or {}, **kwargs) as resp:
                body = await resp.read()
                return {
                    "ok": 200 <= resp.status < 300,
                    "status": resp.status,
                    "ms": round((time.time() - started) * 1000),
                    "bytes": len(body),
                }
    except Exception as exc:  # noqa: BLE001 - returned to control UI
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "ms": round((time.time() - started) * 1000)}


async def warm_asr() -> dict[str, Any]:
    base = env("QWEN_ASR_BASE_URL").rstrip("/")
    api_key = env("QWEN_ASR_API_KEY", os.getenv("OPENAI_API_KEY", "not-needed"))
    sample = Path("/tmp/qwen_asr_warm.wav")
    _blank_wav(sample)
    data = aiohttp.FormData()
    data.add_field("model", os.getenv("QWEN_ASR_MODEL", "Qwen/Qwen3-ASR-0.6B"))
    data.add_field("file", sample.read_bytes(), filename="warm.wav", content_type="audio/wav")
    result = await http_probe("POST", f"{base}/audio/transcriptions", headers={"Authorization": f"Bearer {api_key}"}, data=data)
    state["last_warmup"]["asr"] = result
    return result


async def warm_tts() -> dict[str, Any]:
    base = env("QWEN_TTS_BASE_URL", os.getenv("MINDEXPANDER_TTS_BASE_URL", "")).rstrip("/")
    api_key = env("QWEN_TTS_API_KEY", os.getenv("OPENAI_API_KEY", "not-needed"))
    payload = {
        "model": os.getenv("QWEN_TTS_MODEL", "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"),
        "voice": os.getenv("QWEN_TTS_VOICE", "mindexpander"),
        "input": "MindExpander voice lane warm. Real time deck is online.",
        "response_format": os.getenv("QWEN_TTS_FORMAT", "wav"),
    }
    result = await http_probe("POST", f"{base}/audio/speech", headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}, json=payload)
    state["last_warmup"]["tts"] = result
    return result


async def warm_llm() -> dict[str, Any]:
    base = env("LLM_BASE_URL", os.getenv("MIND_FORGE_BASE_URL", "")).rstrip("/")
    api_key = env("LLM_API_KEY", os.getenv("DEEPSEEK_API_KEY", os.getenv("OPENAI_API_KEY", "not-needed")))
    payload = {
        "model": os.getenv("LLM_MODEL", "deepseek-chat"),
        "messages": [{"role": "user", "content": "warmup: reply with OK"}],
        "max_tokens": 8,
        "temperature": 0,
    }
    result = await http_probe("POST", f"{base}/chat/completions", headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}, json=payload)
    state["last_warmup"]["llm"] = result
    return result


async def run_bot(webrtc_connection: SmallWebRTCConnection):
    logger.info("Starting MindExpander Pipecat pipeline")
    transport = SmallWebRTCTransport(
        webrtc_connection=webrtc_connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )

    stt = OpenAISTTService(
        api_key=env("QWEN_ASR_API_KEY", os.getenv("OPENAI_API_KEY", "not-needed")),
        base_url=env("QWEN_ASR_BASE_URL"),
        settings=OpenAISTTService.Settings(
            model=os.getenv("QWEN_ASR_MODEL", "Qwen/Qwen3-ASR-0.6B"),
            language=Language.EN,
            prompt="Realtime voice chat with MindExpander. Transcribe conversational English.",
        ),
    )
    llm = OpenAILLMService(
        api_key=env("LLM_API_KEY", os.getenv("DEEPSEEK_API_KEY", os.getenv("OPENAI_API_KEY", "not-needed"))),
        base_url=env("LLM_BASE_URL", os.getenv("MIND_FORGE_BASE_URL", "")),
        settings=OpenAILLMService.Settings(
            model=os.getenv("LLM_MODEL", "deepseek-chat"),
            system_instruction=system_prompt(),
        ),
    )
    tts = OpenAITTSService(
        api_key=env("QWEN_TTS_API_KEY", os.getenv("OPENAI_API_KEY", "not-needed")),
        base_url=env("QWEN_TTS_BASE_URL", os.getenv("MINDEXPANDER_TTS_BASE_URL", "")),
        settings=OpenAITTSService.Settings(
            model=os.getenv("QWEN_TTS_MODEL", "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"),
            voice=os.getenv("QWEN_TTS_VOICE", "mindexpander"),
            speed=env_float("QWEN_TTS_SPEED", 1.0),
            instructions=os.getenv(
                "QWEN_TTS_INSTRUCTIONS",
                "Use MindExpander's warm visionary radio-host voice. Natural, clear, real-time.",
            ),
        ),
        sample_rate=int(os.getenv("TTS_SAMPLE_RATE", "24000")),
    )

    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=vad_analyzer()),
    )

    pipeline = Pipeline([
        transport.input(),
        stt,
        user_aggregator,
        llm,
        tts,
        transport.output(),
        assistant_aggregator,
    ])
    task = PipelineTask(pipeline, params=PipelineParams(enable_metrics=True, enable_usage_metrics=True))

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):  # noqa: ARG001
        state["calls_started"] += 1
        logger.info("Client connected; queueing greeting")
        context.add_message({"role": "user", "content": "Give a short MindExpander voice-station greeting."})
        await task.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):  # noqa: ARG001
        logger.info("Client disconnected; cancelling task")
        await task.cancel()

    runner = PipelineRunner(handle_sigint=False)
    await runner.run(task)


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
async def health():
    state["active_peer_connections"] = len(pcs_map)
    return {"ok": True, "state": state, "config": config(redact=True)}


@app.get("/api/config")
async def api_config():
    return config(redact=True)


@app.get("/api/log")
async def api_log(lines: int = 80):
    if not LOG_FILE.exists():
        return {"lines": []}
    return {"lines": LOG_FILE.read_text(errors="replace").splitlines()[-lines:]}


@app.post("/api/warm-up")
async def api_warmup(request: Request):
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    target = body.get("target", "all")
    tasks = []
    if target in {"all", "asr"}:
        tasks.append(("asr", warm_asr()))
    if target in {"all", "llm"}:
        tasks.append(("llm", warm_llm()))
    if target in {"all", "tts"}:
        tasks.append(("tts", warm_tts()))
    if not tasks:
        raise HTTPException(status_code=400, detail="target must be one of all/asr/llm/tts")
    results = {}
    for name, coro in tasks:
        results[name] = await coro
    return {"ok": all(v.get("ok") for v in results.values()), "results": results}


@app.post("/api/cool-down")
async def api_cooldown():
    # This is intentionally conservative: it disconnects local WebRTC sessions and calls an optional
    # endpoint hook. It does not stop external GPU apps unless the endpoint implements that.
    for pc in list(pcs_map.values()):
        await pc.disconnect()
    pcs_map.clear()
    hook = os.getenv("COOLDOWN_URL", "")
    hook_result = await http_probe("POST", hook) if hook else {"ok": True, "skipped": "COOLDOWN_URL unset"}
    return {"ok": hook_result.get("ok", False), "cooldown_hook": hook_result}


@app.post("/api/vad")
async def api_vad(request: Request):
    body = await request.json()
    for key in ["VAD_CONFIDENCE", "VAD_START_SECS", "VAD_STOP_SECS", "VAD_MIN_VOLUME", "VAD_PROVIDER"]:
        short = key.removeprefix("VAD_").lower()
        if short in body:
            os.environ[key] = str(body[short])
    vad_analyzer()
    return {"ok": True, "vad": state["vad"], "note": "New calls use the updated VAD params."}


@app.post("/api/offer")
async def offer(request: dict, background_tasks: BackgroundTasks):
    pc_id = request.get("pc_id")
    if pc_id and pc_id in pcs_map:
        pipecat_connection = pcs_map[pc_id]
        logger.info(f"Reusing peer connection {pc_id}")
        await pipecat_connection.renegotiate(
            sdp=request["sdp"],
            type=request["type"],
            restart_pc=request.get("restart_pc", False),
        )
    else:
        pipecat_connection = SmallWebRTCConnection(ice_servers())
        await pipecat_connection.initialize(sdp=request["sdp"], type=request["type"])

        @pipecat_connection.event_handler("closed")
        async def handle_disconnected(webrtc_connection: SmallWebRTCConnection):
            logger.info(f"Discarding peer connection {webrtc_connection.pc_id}")
            pcs_map.pop(webrtc_connection.pc_id, None)

        background_tasks.add_task(run_bot, pipecat_connection)

    answer = pipecat_connection.get_answer()
    if answer is None:
        raise HTTPException(status_code=500, detail="WebRTC answer was not ready")
    pcs_map[answer["pc_id"]] = pipecat_connection
    state["active_peer_connections"] = len(pcs_map)
    return answer


@app.on_event("shutdown")
async def shutdown_connections():
    await asyncio.gather(*(pc.disconnect() for pc in pcs_map.values()), return_exceptions=True)
    pcs_map.clear()


def main():
    parser = argparse.ArgumentParser(description="MindExpander Pipecat Voice Spaceship")
    parser.add_argument("--host", default=os.getenv("HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8878")))
    args = parser.parse_args()
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
