FROM python:3.11-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/opt/hf \
    TORCH_HOME=/opt/torch \
    OMP_NUM_THREADS=4 \
    DOCLING_ARTIFACTS_PATH=/root/.cache/docling/models

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# CPU wheels only. The default Linux torch package pulls unused CUDA libraries.
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && python -m spacy download en_core_web_sm

RUN docling-tools models download \
    && python -c "from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer; HuggingFaceTokenizer.from_pretrained(model_name='nomic-ai/nomic-embed-text-v1', max_tokens=8192)"

COPY app ./app

CMD ["python", "-m", "app.ingest"]
