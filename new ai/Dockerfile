FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FISCYCLE_WATER_V2_ARTIFACTS=/service/artifacts \
    OMP_NUM_THREADS=2 \
    OPENBLAS_NUM_THREADS=2 \
    PORT=8002

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home ai

WORKDIR /service
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY app/ app/
ARG MODEL_DIR=artifacts/v2.1.0-optimized
COPY ${MODEL_DIR}/bundle.joblib ${MODEL_DIR}/freeze.json artifacts/
RUN python -c "from pathlib import Path; from app.water_v2.api import load_bundle; load_bundle(Path('artifacts'))"

USER 10001
EXPOSE 8002
HEALTHCHECK --start-period=30s --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import json,os,urllib.request; u='http://127.0.0.1:'+os.environ['PORT']+'/health'; assert json.load(urllib.request.urlopen(u,timeout=3))['ready']"
CMD ["sh", "-c", ": \"${FISCYCLE_AI_SERVICE_TOKEN:?Set a service token}\"; exec python -m uvicorn app.water_v2.api:app --host 0.0.0.0 --port \"$PORT\" --workers 1 --no-proxy-headers"]
