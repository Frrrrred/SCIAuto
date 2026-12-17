ARG SYSTEM=scratch
FROM ${SYSTEM} AS application
USER root
ENV SCIAUTO_CONTAINER_MODE=1 SCIAUTO_BIND_HOST=0.0.0.0 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN --mount=type=bind,source=.,target=/dist,readonly \
    python3 -m pip install --no-index --no-deps --no-compile --no-cache-dir /dist/*.whl && python3 -B /dist/install_runtime.py
COPY LICENSE THIRD_PARTY_NOTICES.md /app/
COPY third_party/hacl/CPython-LICENSE /app/third_party/hacl/CPython-LICENSE
ARG SOURCE_COMMIT
ARG VERSION
ENV SCIAUTO_IMAGE_VERSION=${VERSION}
LABEL org.opencontainers.image.revision=${SOURCE_COMMIT} org.opencontainers.image.version=${VERSION} org.opencontainers.image.licenses=MIT
ENTRYPOINT []
FROM application AS workbench
RUN install -d -m 0755 -o sciauto -g sciauto /data/projects && install -d -m 0700 -o sciauto -g sciauto /home/sciauto/.sciauto_blind_vault /home/sciauto/.config/sciauto/credentials /run/sciauto-ipc
USER sciauto
CMD ["sciauto-workbench","--no-browser","--port","56442","--library","/data/projects"]
FROM application AS science
WORKDIR /workspace
CMD ["python3","-B","/app/docker/sandbox_runner.py","--role","science","--port","8765","--workspace","/workspace"]
FROM application AS typesetter
WORKDIR /workspace
CMD ["python3","-B","/app/docker/sandbox_runner.py","--role","typesetter","--port","8767","--workspace","/workspace"]
FROM application AS paper
USER sciauto
CMD ["python3","-B","-m","workbench.research_mcp_server","--bind","0.0.0.0","--http-port","8766"]
