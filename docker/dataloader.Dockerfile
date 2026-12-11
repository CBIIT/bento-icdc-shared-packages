FROM python:3.11-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=dataloader_source /requirements.txt ./requirements.txt
# elasticsearch==7.13 references np.float_, which NumPy 2 removed; pandas 3 requires NumPy 2.
RUN python -m pip install --no-cache-dir -r requirements.txt "numpy<2" "pandas<3"

COPY security/constraints.txt /build/constraints.txt
COPY packages/icdc-jbrowse-reference /build/package
RUN python -m pip install --no-cache-dir -c /build/constraints.txt /build/package \
    && python -m pip check \
    && rm -rf /build

COPY --from=dataloader_source /es_loader.py /icdc_schema.py /props.py ./
COPY --from=dataloader_source /bento ./bento
COPY --from=dataloader_source /config/props-icdc.yml ./config/props-icdc.yml
COPY --from=backend_source /src/main/resources/yaml/es_indices_icdc.yml ./config/indices.yml
COPY --from=model_source /model-desc/icdc-model.yml /model-desc/icdc-model-props.yml ./model/
COPY docker/run-dataloader.py ./run-dataloader.py

ENV BENTO_NO_LOG=true PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "run-dataloader.py"]
