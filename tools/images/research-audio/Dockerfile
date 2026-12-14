FROM sciauto-science-spss:py312-readstat138-r3
USER root
RUN python -m pip install --timeout 180 --retries 4 --no-cache-dir --only-binary=:all: faster-whisper==1.2.1
COPY fetch_model.py /tmp/sciauto-fetch.py
COPY --from=weights model.bin /opt/sciauto-small/model.bin
RUN python /tmp/sciauto-fetch.py

