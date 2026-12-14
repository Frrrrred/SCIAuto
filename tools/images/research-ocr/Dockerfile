# Build against SCIAuto's installed research image 36d8ecafe1f2.
FROM sciauto-research:tex-typst-r3
USER root
RUN apt-get -o Acquire::Retries=2 update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends poppler-utils tesseract-ocr tesseract-ocr-eng tesseract-ocr-chi-sim && rm -rf /var/lib/apt/lists/*
