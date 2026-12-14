ARG PYTHON_BASE=python:3.12-slim
FROM ${PYTHON_BASE} AS research-runtime

LABEL org.opencontainers.image.title="SCIAuto"
LABEL org.opencontainers.image.description="Local-first multi-host scientific research workbench (MIT License)"
LABEL org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SCIAUTO_CONTAINER_MODE=1 \
    SCIAUTO_BIND_HOST=0.0.0.0

RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=2 update \
    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=2 install -y --no-install-recommends \
        git openssh-client ca-certificates texlive-xetex texlive-luatex texlive-fonts-recommended fonts-wqy-microhei biber \
    && rm -rf /var/lib/apt/lists/*

RUN python -m pip install --no-cache-dir --only-binary=:all: --report /usr/local/share/sciauto-python-packages.json \
    numpy==2.2.6 nibabel==5.3.2 pydicom==3.0.2 typst==0.15.2 pypdf==5.9.0

FROM scratch AS tectonic-cache
FROM research-runtime AS workstation-runtime
RUN --mount=type=bind,from=tectonic-cache,target=/run/tectonic-input <<'SH'
set -eu
arch="$(dpkg --print-architecture)"
if [ "$arch" = amd64 ] || [ "$arch" = arm64 ]; then
    python3 - "$arch" <<'PY'
import hashlib
import io
import shutil
import sys
import tarfile
from pathlib import Path
from urllib.request import urlopen

version = "0.17.0"
target, expected = {
    "amd64": ("x86_64", "8533d07f9ccbd7a65824b9e0459041bca34af1eb33daba48f59215593753a3b7"),
    "arm64": ("aarch64", "b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8"),
}[sys.argv[1]]
asset = f"tectonic-{version}-{target}-unknown-linux-musl.tar.gz"
url = f"https://github.com/tectonic-typesetting/tectonic/releases/download/tectonic%40{version}/{asset}"
cached = Path("/run/tectonic-input") / asset
if cached.is_file():
    archive = cached.read_bytes()
else:
    with urlopen(url, timeout=90) as response:
        archive = response.read()
if hashlib.sha256(archive).hexdigest() != expected:
    raise ValueError("Tectonic archive checksum mismatch")

binary = Path("/usr/local/bin/tectonic")
with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as package:
    member = package.getmember("tectonic")
    if not member.isfile() or not (member.mode & 0o111):
        raise ValueError("Expected a regular executable named tectonic")
    with package.extractfile(member) as src, binary.open("xb") as dst:
        shutil.copyfileobj(src, dst)
binary.chmod(0o755)
PY
else
    apt-get update && apt-get install -y --no-install-recommends tectonic && rm -rf /var/lib/apt/lists/*
fi
SH


RUN useradd -m -u 1000 -s /bin/bash sciauto

FROM scratch AS public-app
COPY pyproject.toml setup.py README.md LICENSE THIRD_PARTY_NOTICES.md sciauto.sh /app/
COPY sciauto /app/sciauto
COPY workbench /app/workbench
COPY frontend /app/frontend
COPY release /app/release
COPY docker /app/docker
COPY tools /app/tools

FROM workstation-runtime
WORKDIR /app
COPY --from=public-app /app/ /app/

RUN mkdir -p /data/projects /data/dist /run/sciauto-ipc \
    && install -d -m 0700 -o sciauto -g sciauto \
        /home/sciauto/.sciauto_blind_vault /home/sciauto/.config/sciauto/credentials /run/sciauto-ipc \
    && chmod +x /app/sciauto.sh \
    && chown -R root:root /app && chmod -R go-w /app \
    && chown sciauto:sciauto /data/projects

USER sciauto
EXPOSE 56442

HEALTHCHECK --interval=30s --timeout=5s --start-period=12s --retries=3 \
    CMD ["python3", "-c", "import socket; s = socket.create_connection(('127.0.0.1', 56442), timeout=3); s.close()"]

ENTRYPOINT ["/app/sciauto.sh"]
CMD ["python3", "-B", "frontend/local_server.py", "--no-browser", "--port", "56442", "--library", "/data/projects"]
