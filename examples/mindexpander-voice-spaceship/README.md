# MindExpander Pipecat Voice Spaceship

A fork-local Pipecat voice agent station for right-now browser voice chat:

- SmallWebRTC browser mic/speaker client at `/client/`.
- Neon control front at `/`.
- Qwen ASR via OpenAI-compatible `/v1/audio/transcriptions`.
- MindExpander Qwen3-TTS 1.7B quality voice via OpenAI-compatible `/v1/audio/speech`.
- OpenAI-compatible LLM endpoint for your existing model lane.
- Warm buttons for ASR / LLM / TTS / all.
- Cool-down button for local WebRTC sessions and optional `COOLDOWN_URL` hook.
- VAD controls. FireRedVAD is the requested target; Pipecat in-tree fallback is Silero until a FireRed adapter is added.
- Docker/Compose packaging for Hostinger VPS.

## Local quickstart

```bash
cd examples/mindexpander-voice-spaceship
cp .env.example .env
# edit endpoint URLs + keys
uv run --extra runner --extra webrtc --extra openai python app.py --host 0.0.0.0 --port 8878
```

Open: http://localhost:8878

## Docker quickstart

```bash
cd examples/mindexpander-voice-spaceship
cp .env.example .env
# edit .env
docker compose up -d --build
```

Open: http://SERVER:8878

## Warmup commands

```bash
curl -X POST http://localhost:8878/api/warm-up -H 'content-type: application/json' -d '{"target":"asr"}'
curl -X POST http://localhost:8878/api/warm-up -H 'content-type: application/json' -d '{"target":"llm"}'
curl -X POST http://localhost:8878/api/warm-up -H 'content-type: application/json' -d '{"target":"tts"}'
curl -X POST http://localhost:8878/api/warm-up -H 'content-type: application/json' -d '{"target":"all"}'
```

## Hostinger deploy path

The API confirmed one running VPS: `srv1600947.hstgr.cloud` with VM id `1600947`.

The included helper assumes SSH is already configured:

```bash
cd examples/mindexpander-voice-spaceship
export HOSTINGER_VPS_HOST=root@srv1600947.hstgr.cloud
./scripts/deploy-hostinger-ssh.sh
```

If SSH is not configured yet, add the public key in Hostinger VPS panel/API first, then rerun.

## Required endpoint shape

All three AI lanes are intentionally OpenAI-compatible so the app can swap Modal, vLLM-Omni, RunPod, or custom endpoints without frontend changes:

- ASR: `POST $QWEN_ASR_BASE_URL/audio/transcriptions` with multipart `file` and `model`.
- LLM: `POST $LLM_BASE_URL/chat/completions`.
- TTS: `POST $QWEN_TTS_BASE_URL/audio/speech` with JSON `model`, `voice`, `input`, `response_format`.

## Production notes

- Use HTTPS in front of WebRTC for browser mic permissions. Caddy/nginx is enough.
- Add a TURN server if STUN-only fails on mobile/cellular networks.
- Do not commit `.env`.
- Real FireRedVAD support still needs an analyzer adapter or external VAD service; current runtime reports Silero fallback honestly.
