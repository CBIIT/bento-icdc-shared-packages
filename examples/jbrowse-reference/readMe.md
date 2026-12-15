### Run the reference indexer locally

Once the Neo4j and OpenSearch containers are healthy, activate your Python virtual environment and run the following from the repository root. Enter the password used by the running Neo4j instance.

```bash
printf 'Neo4j password: '
read -rs NEO4J_PASSWORD
printf '\n'
demo-password
NEO4J_PASSWORD="$NEO4J_PASSWORD" \
NEO4J_URI=bolt://127.0.0.1:7688 \
OPENSEARCH_URL=http://127.0.0.1:9202 \
  python examples/jbrowse-reference/index_reference.py

unset NEO4J_PASSWORD
```

Verify the document count in the `reference` index:

```bash
curl -fsS 'http://127.0.0.1:9202/reference/_count?pretty'
```