#!/bin/sh
# OpenSSH invokes this program with its prompt. The credential is per invocation.
case "$1" in
  *"assword:"*)
    if [ -n "$SCIAUTO_PROMPT_PORT" ]; then exec "$SCIAUTO_PROMPT_PY" -I -B "$SCIAUTO_PROMPT_HELPER"; fi
    printf '%s\n' "$SCIAUTO_SSH_ONCE" ;;
  *) exit 1 ;;
esac
