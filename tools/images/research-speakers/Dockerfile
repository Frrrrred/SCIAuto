FROM sciauto-research:whisper-small-r3
COPY *.whl /tmp/deps/
RUN python -m pip install --no-index --no-deps /tmp/deps/*.whl && rm -r /tmp/deps
COPY embedding.onnx segmentation.onnx REVERB-LICENSE /opt/sciauto-speakers/
