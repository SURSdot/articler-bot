FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Hugging Face Spaces запускает контейнеры от UID 1000
RUN useradd -m -u 1000 user

WORKDIR /home/user/app

COPY --chown=user:user requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=user:user . ./
RUN mkdir -p /home/user/app/data/media && chown -R user:user /home/user/app/data

USER user

ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH \
    APP_HOST=0.0.0.0 \
    APP_PORT=7860

EXPOSE 7860

CMD ["python", "main.py"]