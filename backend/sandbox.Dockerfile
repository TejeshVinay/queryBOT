ARG BASE_IMAGE
FROM ${BASE_IMAGE}

COPY sandbox.requirements.txt /tmp/querybot-sandbox-requirements.txt
RUN /usr/local/bin/python -m pip install --no-cache-dir --only-binary=:all: --require-hashes -r /tmp/querybot-sandbox-requirements.txt

USER 65532:65532
WORKDIR /tmp
