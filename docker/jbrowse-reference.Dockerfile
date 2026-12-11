FROM python:3.12-slim

WORKDIR /tmp/build
COPY security/constraints.txt ./constraints.txt
COPY packages/icdc-jbrowse-reference ./package
RUN python -m pip install --no-cache-dir -c constraints.txt './package[neo4j]' \
    && python -m pip check \
    && rm -rf /tmp/build/package

WORKDIR /demo
COPY examples/jbrowse-reference/index_reference.py examples/jbrowse-reference/*.yml ./
