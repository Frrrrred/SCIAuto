FROM sciauto-science-spss:py312-readstat138-r3
USER root
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources && \
    apt-get -o Acquire::Retries=2 update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends texlive-xetex fonts-wqy-microhei libportaudio2 && \
    rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir --only-binary=:all: "typst==0.15.2"
COPY iris.csv /opt/sciauto/iris.csv
