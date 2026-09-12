FROM python@sha256:8edbf9e42c7fb168b9c523718ed907117e6d2e60f5889c0c499bbda3a787da53

ENV HOME=/home/webhook \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    git \
    openssh-client \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --only-binary :all: flask==3.1.3 gunicorn==26.0.0

RUN groupadd --gid 10001 webhook \
    && useradd --uid 10001 --gid 10001 --create-home \
        --home-dir /home/webhook --shell /usr/sbin/nologin webhook \
    && install -d -m 0700 -o webhook -g webhook /home/webhook/.ssh /tf-secrets

COPY server.py .
COPY deploy-local.sh .
RUN chmod +x deploy-local.sh

USER 10001:10001

EXPOSE 9000

CMD ["gunicorn", "-b", "0.0.0.0:9000", "-w", "1", "server:app"]
