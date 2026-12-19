# CiteTrail | LangGraph Agentic RAG

**Built by [Hamza Bin Maqsood](https://github.com/Hamzabinmaqsood)**

Ask a question about indexed documents. CiteTrail returns an answer with passage-level citations or explains why it could not verify one. Inspect the search attempts, matching chunks, verification outcome and node timings in the browser or through FastAPI.

![CiteTrail workspace with document filters, an adjustable retrieval limit and starter questions](docs/citetrail-dark.png)

[Verified answer and execution trace](docs/citetrail-answer.png) · [Light theme](docs/citetrail-workspace.png)

Screenshots use fictional documents and the local evaluation provider. The timings shown exclude hosted Gemini inference.

[Original code audit](docs/audit.md) · [Typed workflow](app/agent/workflow.py) · [Evaluation data](eval/dataset.json) · [Measured results](eval/results-baseline.json) · [MCP tools](mcp_server.py)

## Workflow

```text
PDF / MD / TXT -> extract -> overlapping chunks -> Gemini embeddings -> PostgreSQL
                                                                         |
POST /chat -> query_rewriter -> retriever <----------------------- pgvector
                  ^                |
                  |                v
                  |         relevance_grader ---- sufficient ----> synthesizer
                  |                |                                    |
                  |           insufficient                              v
                  |                |                            citation_verifier
                  |                v                              |            |
                  +-- once -- retry_or_abstain                 supported     rejected
                                   |                              |            |
                               exhausted                          v            v
                                   +-------> abstain          cited answer   abstain
```

1. `app/agent/planner.py` normalizes Unicode and spacing. On a retry it expands known acronyms such as RTO or simplifies the search terms. The original question stays unchanged for grading and answering.
2. `app/rag_service.py` embeds the search query. Unfiltered search uses cosine distance with an HNSW index available. Scoped queries materialize the requested document subset before ranking so other documents cannot displace matches. Each query keeps its original `top_k` and filters.
3. `app/agent/workflow.py` rejects weak matches before asking Gemini whether the remaining evidence answers every part. Insufficient evidence triggers at most one new search. The graph never synthesizes from a failed grade.
4. `app/provider.py` requests structured, atomic claims with exact quotes. Code checks each quote against its approved chunk ID. A separate Gemini call judges entailment and completeness. Every claim must pass. The server assigns inline labels and drops the entire draft if a check fails.

Routing is bounded and deterministic given model decisions. A verifier using the same model can still make correlated mistakes. A verified response means these checks passed. Review the quoted text when correctness matters.

## Local setup

Use Docker Compose with Linux containers. The API image includes Python 3.12. A Gemini API key enables real ingestion and chat. The local benchmark needs PostgreSQL but no hosted model key. The stack uses FastAPI, Pydantic v2, LangGraph, SQLAlchemy Async, asyncpg, PostgreSQL 16 with pgvector, Google Gen AI, optional LangSmith, FastMCP and a self-hosted HTML/CSS/JavaScript interface.

### Windows PowerShell 5.1 with Docker Desktop

Use this path if Python 3.12 is missing or you prefer to leave your existing Python installation alone. Open Docker Desktop and wait for the engine to start. Run the following from the project folder.

```powershell
docker info --format '{{.OSType}}'
```

Continue when the output is `linux`. An error about `dockerDesktopLinuxEngine` means the Docker client cannot reach the Linux engine. Check Docker Desktop, switch to Linux containers if necessary and retry the check. If Docker Desktop reports a WSL error, check `wsl.exe --status`.

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
notepad.exe .env
```

Set `GEMINI_API_KEY` locally, save and close the editor. You can leave it blank for the health check and sample benchmark. No local virtual environment, pip or PowerShell execution policy change is needed.

```powershell
docker compose --profile app up -d --build --wait
if ($LASTEXITCODE -ne 0) { throw 'Check docker compose --profile app logs --tail 50' }
Invoke-RestMethod http://127.0.0.1:8000/health
Start-Process 'http://127.0.0.1:8000/'
```

Run the optional sample evaluation inside the API container.

```powershell
docker compose --profile app exec -T api python eval/run_eval.py
```

The `app` profile publishes only the web service at `127.0.0.1:8000`. It connects to PostgreSQL at `db:5432` on the Compose network and overrides the host-side `DATABASE_URL`. Windows can reserve port 5432 or use it for another database without affecting the app. Use a URL-safe local `POSTGRES_PASSWORD`.

If a previous build failed to bind `127.0.0.1:5432`, run `git pull --ff-only` followed by `docker compose --profile app up -d --wait`. Compose applies the new network settings and keeps the existing database volume. Use the same Compose command after changing `.env`. Stop both services with `docker compose --profile app down`.

### Native Python 3.12 with a containerized database

Use this alternative for local development and pytest. Run the following commands in Bash from the repository root.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp -n .env.example .env
docker compose -f docker-compose.yml -f docker-compose.host.yml up -d --wait db
docker compose exec -T db psql -U raguser -d ragdb -c 'CREATE EXTENSION IF NOT EXISTS vector;'
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The extra file [docker-compose.host.yml](docker-compose.host.yml) publishes PostgreSQL on loopback for clients outside Docker, including native pytest and MCP. If 5432 is unavailable, set `POSTGRES_HOST_PORT=15432` in `.env`, use the same host port in `DATABASE_URL` and `TEST_DATABASE_URL`, and rerun the two-file Compose command. PostgreSQL always uses port 5432 inside its container.

On Windows PowerShell, use `py -3.12 -m venv .venv` and `.\.venv\Scripts\Activate.ps1`. Copy the template with `if (!(Test-Path .env)) { Copy-Item .env.example .env }`. The remaining Python and Compose commands are the same.

Set `GEMINI_API_KEY` in the untracked `.env` and restart the API before indexing. Open [the workspace](http://127.0.0.1:8000/) or [OpenAPI docs](http://127.0.0.1:8000/docs). The app starts with an empty index on a new database. The benchmark uses its own temporary corpus.

New Compose volumes run `infra/init.sql`. Existing volumes retain their credentials and data. The extension command above also handles pre-existing development volumes. The API bootstraps tables and the cosine HNSW index when enabled. No existing vectors are converted. See the [compatibility checks](docs/audit.md#compatibility-and-limits) before reusing a database.

### Try CiteTrail in the browser

1. Open the [workspace](http://127.0.0.1:8000/) with a Gemini key configured. On an empty index, choose **Try a sample** to read the fictional backup policy. **Index sample** sends it to Gemini for embedding and saves it in PostgreSQL until deleted. Normal API charges may apply. You can also upload a PDF, Markdown or text document.
2. Select the document you want to search or choose **All documents**. The starter actions adapt to the selection. **Top K** limits passages per search. Press Enter to send a question or Shift+Enter to add a line.
3. The sample preloads “How long are backups retained?” Send it, then select a numbered citation to inspect the exact quote. Copy the answer with its references or expand **Agent Execution Trace** to review retries and timings.
4. Ask “What is the insurance premium?” with only the sample selected. The agent should decline after two searches. **New chat** clears the on-screen messages and keeps the index. Each question runs independently.

The side panel collapses on desktop and opens as a drawer on phones. CiteTrail starts in dark mode. Use the sun or moon in the header to switch themes. The browser saves the theme preference locally. The app serves its own fonts, icons and artwork.

### First API request

In a second Bash terminal, use a disposable sample document. These examples assume local access with `API_TOKEN` empty. With a token configured, include `-H "Authorization: Bearer $API_TOKEN"` on each data request using a token from your shell.

```bash
printf 'Encrypted backups are retained for 21 days. The backup region is Dublin.\n' > /tmp/citetrail-demo.txt
curl -fsS -F file=@/tmp/citetrail-demo.txt http://127.0.0.1:8000/ingest
curl -fsS http://127.0.0.1:8000/documents
curl -fsS http://127.0.0.1:8000/chat -H 'Content-Type: application/json' \
  -d '{"question":"How long are encrypted backups retained?","top_k":4}'
```

Try asking for the disaster insurance premium to exercise the abstention path on this sample. To search just this document, include `"document_ids":[1]` in the JSON, replacing 1 with the ID returned by ingestion.

| Endpoint | Contract |
| --- | --- |
| `GET /` | Browser workspace with document-scoped starters, expandable passages and Agent Execution Trace |
| `GET /health` | Checks database access and reports whether a Gemini key is configured. It does not send a billable probe. |
| `GET /documents` | Newest first. Use `limit` from 1 to 100 and set `before_id` to the last ID on the previous page. |
| `POST /ingest` | Multipart field `file`. Returns 201. PDF, UTF-8 Markdown or TXT, up to 8 MiB, 150 PDF pages and 256 chunks. No OCR. |
| `DELETE /documents/{doc_id}` | Removes a document and its chunks. Unknown IDs return 404. |
| `POST /chat` | Question up to 4,000 characters. Optional `top_k` from 1 to 10, default 4. Optional `document_ids` of 1 to 25 positive IDs. |

The [schemas](app/schemas.py) define `answer`, `sources`, final-attempt `retrieved` references, `groundedness`, `reason`, ordered `route`, `retry_count`, `trace` and total `latency_ms`. Each source includes a one-based citation ID, document ID, filename, stable chunk ID, zero-based chunk index, cosine similarity and verbatim excerpt. Similarity is a retrieval score. It is not a probability. Trace counts refer to matches, approved evidence or citations, depending on the node.

An abstention returns HTTP 200 with empty sources and `insufficient_evidence` or `citation_check_failed`. Malformed requests use 400 or 422, unsupported formats 415, oversized inputs 413, missing authorization 401, invalid provider responses 502, unavailable dependencies 503 and deadlines 504.

## Configuration

See [`.env.example`](.env.example) and [`app/config.py`](app/config.py). Environment variables override the local file. Use a secret manager in deployments.

| Variable | Default or behavior |
| --- | --- |
| `DATABASE_URL` | SQLAlchemy `postgresql+asyncpg` URL for the local Compose database. In a container use a reachable database hostname. |
| `POSTGRES_PASSWORD` | Compose bootstrap only. Update the URL to match. The template password is for local development. |
| `AUTO_INIT_DB` | `true` creates missing tables, extension and index. Use `false` for an already provisioned runtime role. |
| `GEMINI_API_KEY` | Empty. Needed for embeddings, grading, synthesis and verification. |
| `CHAT_MODEL` | `gemini-3.5-flash-lite`. Use a Gemini model supporting structured output. |
| `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS` | `gemini-embedding-001` with 768 dimensions. This adapter uses retrieval task types. Keep the embedding space consistent across the index. |
| `MIN_SIMILARITY` | `0.35` candidate floor. Calibrate against a representative corpus. |
| `MODEL_TIMEOUT_SECONDS` | 20 seconds per SDK operation including up to three attempts for transient failures. The graph's one search retry is a separate limit. |
| `CHAT_TIMEOUT_SECONDS`, `INGEST_TIMEOUT_SECONDS` | Overall processing deadlines of 90 and 180 seconds respectively. |
| `API_TOKEN` | Empty for trusted local use. If set, the data endpoints require a shared bearer token. Enter it in the browser unlock form. The UI keeps it in memory. |
| `LANGCHAIN_TRACING_V2`, `LANGCHAIN_API_KEY`, `LANGCHAIN_PROJECT` | Set the flag to `true` and supply a key to enable LangSmith. Project defaults to `citetrail-rag`. Missing credentials leave local timings enabled. |

The LangSmith client hides run inputs and outputs. Metadata, errors and timing information can still leave the process. Keep tracing disabled unless the destination is approved. Gemini receives document text for embeddings and relevant excerpts for generation. Ingestion uses 900-character windows with 150-character overlap and L2-normalized batches of up to 16 vectors.

## Evaluation

Start the database as above. The script creates a randomly named schema, indexes the sample files through FastAPI, runs the compiled graph and drops that schema on exit. Use a development database with the vector extension and schema creation privileges. Neither mode requires a running HTTP server.

```bash
python eval/run_eval.py
python eval/run_eval.py --top-k 4 --repeat 5 > /tmp/citetrail-repeat.json
# Sends the synthetic corpus and questions to Gemini and can incur charges
python eval/run_eval.py --provider gemini > /tmp/citetrail-gemini.json
```

### Measured local baseline

[Raw per-case results](eval/results-baseline.json) from `python eval/run_eval.py` on 18 December 2026. Linux x86-64, Python 3.12.16, PostgreSQL 16.2, pgvector 0.6.2, LangGraph 1.3.4. One sequential pass over [18 synthetic questions](eval/dataset.json), seven documents and eight chunks. Eight single-chunk questions, four multi-chunk questions and six unanswerable questions.

| Metric | Observed | Scoring rule |
| --- | ---: | --- |
| Retrieval hit at 4 | 12/12 (100%) | Every required chunk appears in the final candidate set |
| Citation and factual coverage | 10/12 (83.3%) | All expected chunks, matching inline labels, exact quotes and expected answer fragments are present |
| Multi-chunk coverage | 3/4 (75%) | Same strict check across two required chunks |
| Correct abstentions | 6/6 (100%) | Unanswerable questions receive an abstention with no sources |
| False abstentions | 2/12 (16.7%) | Answerable questions rejected |
| Retrieval retries | 9/18 | Questions requiring a second search |
| End-to-end p50 / p95 | 6.837 / 7.886 ms | In-process HTTP request through response parsing, excluding ingestion |

The baseline uses deterministic 768-dimensional hashed token vectors and an extractive term-matching provider with a 0.12 similarity floor. It exercises real PostgreSQL, pgvector, FastAPI, LangGraph branching and citation validation. It excludes network transport and live Gemini inference. Do not use these timings or scores to estimate hosted model performance. No live Gemini benchmark was run.

The grader missed inflections in the release freeze and warehouse questions. Both had the right chunks. The RTO acronym case recovered on retry. The scorer checks expected strings and can reject correct paraphrases. Use `--dataset path/to/data.json` to supply representative cases. Map each expected `filename#chunk_index` to a verbatim answer fragment, or use an empty object for an unanswerable question.

## MCP server

Initialize the database once with FastAPI. Then start the independent read-only server from the repository root.

```bash
python mcp_server.py
```

It speaks MCP over stdio and waits for a client. No web server or listening port is required. Configure a local MCP host with an absolute virtual environment interpreter path and the project working directory. If the host ignores `cwd`, provide `DATABASE_URL` and `GEMINI_API_KEY` via its secret environment settings.

```json
{
  "mcpServers": {
    "citetrail": {
      "command": "/absolute/path/to/repo/.venv/bin/python",
      "args": ["/absolute/path/to/repo/mcp_server.py"],
      "cwd": "/absolute/path/to/repo"
    }
  }
}
```

| Tool | Example arguments | Output |
| --- | --- | --- |
| `list_documents` | `{"limit":25}` | Document metadata. Use `before_id` to paginate. |
| `get_document_chunks` | `{"document_id":1,"offset":0,"limit":5}` | Ordered raw passages, up to 20 per page |
| `search_knowledge_base` | `{"query":"backup retention","top_k":4,"document_ids":[1]}` | Raw nearest passages with scores. Requires Gemini embeddings. |

Use actual IDs returned by `list_documents`. The MCP process uses database credentials directly and does not use the HTTP bearer token. Give it a read-only role and connect only trusted hosts. Retrieved text can contain untrusted instructions.

## Verification and deployment

```bash
python -m pip check
python -m ruff check .
python -m ruff format --check .
python -m mypy app eval mcp_server.py
# Use the local disposable Compose database or a dedicated test instance
export TEST_DATABASE_URL=postgresql+asyncpg://raguser:ragpassword@localhost:5432/ragdb
python -m pytest -q
docker build -t citetrail-rag .
```

PowerShell users can set `$env:TEST_DATABASE_URL` to the same URL before pytest. With no test URL the database integration tests are skipped. Tests use simulated provider responses and a mocked LangSmith client. No paid calls are needed.

The [Dockerfile](Dockerfile) runs the API as a non-root user. Supply runtime secrets separately. Plain Compose starts only the database. The optional `app` profile also builds and starts the API. Before exposing this shared corpus, enable the token, terminate TLS, enforce request and rate limits at the gateway, isolate untrusted PDF parsing, and set up backups and restore drills. Use separate identity and authorization controls for tenant isolation. Chat is stateless and each request stands alone.
