#!/bin/sh
set -eu

prepare_model() {
    until ollama list >/dev/null 2>&1; do
        sleep 2
    done
    until ollama show "$PEI_COPILOT_OLLAMA_MODEL" >/dev/null 2>&1; do
        if ollama pull "$PEI_COPILOT_OLLAMA_MODEL"; then
            break
        fi
        echo 'Не удалось загрузить модель Ollama. Повтор через 30 секунд.' >&2
        sleep 30
    done
}

ollama serve &
server_pid=$!
prepare_pid=
if [ "${PEI_OLLAMA_AUTO_PULL:-1}" = "1" ]; then
    prepare_model &
    prepare_pid=$!
fi
trap 'kill "$server_pid" ${prepare_pid:+"$prepare_pid"} 2>/dev/null || true' TERM INT
status=0
wait "$server_pid" || status=$?
[ -z "$prepare_pid" ] || kill "$prepare_pid" 2>/dev/null || true
exit "$status"
