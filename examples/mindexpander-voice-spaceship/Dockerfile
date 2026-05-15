FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PORT=8878 \
    HOST=0.0.0.0 \
    UV_SYSTEM_PYTHON=1

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential curl git libgl1 libglib2.0-0 libsndfile1 ffmpeg ca-certificates \
  && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY examples/mindexpander-voice-spaceship ./examples/mindexpander-voice-spaceship
RUN uv pip install --no-cache-dir -e '.[runner,webrtc,openai,silero]'

EXPOSE 8878
CMD ["python", "examples/mindexpander-voice-spaceship/app.py", "--host", "0.0.0.0", "--port", "8878"]
