ARG OLLAMA_BASE_IMAGE=ollama/ollama:0.40.18
FROM ${OLLAMA_BASE_IMAGE}

RUN install -d -o 10004 -g 10004 /var/lib/ollama /var/lib/ollama/models
COPY infra/ollama-start.sh /usr/local/bin/pei-ollama-start
USER 10004:10004
ENTRYPOINT ["/bin/sh", "/usr/local/bin/pei-ollama-start"]
