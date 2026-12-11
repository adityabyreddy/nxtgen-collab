FROM debian:bookworm-slim

ENV PROJECT_WORKDIR=/opt/workspace

RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    curl \
    git \
    ca-certificates \
    jq \
    gh \
    nodejs \
    npm && \
    npm install --global @github/copilot

COPY run.sh /opt/run.sh


RUN chmod +x /opt/run.sh && \
    mkdir -p $PROJECT_WORKDIR && \
    rm -rf /var/lib/apt/lists/*

WORKDIR $PROJECT_WORKDIR

CMD ["bash", "/opt/run.sh"]
