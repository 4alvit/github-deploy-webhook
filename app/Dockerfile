FROM python@sha256:bdfdb96fcbc6b7c628ed3da5ff71be311ff4c80babe1a1c1099298380f53b836

ENV HOME=/home/webhook \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt /app/requirements.txt

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    git \
    openssh-client \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --only-binary :all: -r /app/requirements.txt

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
