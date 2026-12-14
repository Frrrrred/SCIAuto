FROM sciauto-research:tex-typst-r3
USER root
RUN apt-get -o Acquire::Retries=1 update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends texlive-fonts-recommended && rm -rf /var/lib/apt/lists/*
