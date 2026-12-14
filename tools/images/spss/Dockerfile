ARG SOURCE_IMAGE=clawsgo-science-python:20261013-093518
FROM ${SOURCE_IMAGE}
USER root
COPY *.whl /tmp/sciauto-dependencies/
RUN python -m pip install --no-index --no-deps /tmp/sciauto-dependencies/*.whl && python -c "import pyreadstat, narwhals, numpy; assert pyreadstat.__version__ == '1.3.8'"
USER 10001:10001
