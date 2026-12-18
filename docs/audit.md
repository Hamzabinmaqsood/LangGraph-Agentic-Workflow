# Audit of the original DocuMind service

The baseline is [803a8fb](https://github.com/Hamzabinmaqsood/LangGraph-Agentic-Workflow/tree/803a8fb7f1f1d4b6e5101a13f6c2f0fb2e0fe9bc) on `main`. This was a source review before implementation. No production database, deployed instance, credentials or sample corpus were supplied. The files do not reveal what a deployment has actually indexed.

| Original path | Observed behavior and risk | Upgrade |
| --- | --- | --- |
| `requirements.txt`, `Dockerfile`, `docker-compose.yml` | Lower bounds only. The API ran as root. Compose published PostgreSQL on all interfaces using a fixed development password. No graph, MCP server, benchmark or tests. | Pin direct dependencies, run as a non-root user, bind the development database to loopback, support a configurable password and add a verification suite. |
| `app/config.py` | Required a Gemini key at import, including for health and document listing. A changed embedding dimension could silently disagree with the existing table until a query failed. | Defer client creation, mask sensitive settings, check the database dimension at startup. |
| `app/database.py` | Async SQLAlchemy with asyncpg, `documents` and `document_chunks`, cascading foreign key, cosine HNSW. `created_at` was typed as a string despite the timestamp column. Startup DDL ran unconditionally. | Preserve the schema, use datetime values, serialize bootstrap DDL and allow a preprovisioned database with DDL disabled. |
| `app/rag_service.py` | PDF extraction or lossy UTF-8 decoding of any other file, 900-character windows with 150 overlap, 16-item Gemini batches, L2 normalization. A short embedding response could truncate a plain `zip` and leave an incorrect chunk count. | Validate file type, encoding, size, page and chunk counts, embedding count, vector norm and dimensions. Commit the document and all chunks together. |
| `app/rag_service.py` | One nearest-neighbor query and a free-form prompt. Every candidate became a source, even for an unsupported answer. Only the opening 220 characters appeared in excerpts. No citation check or retrieval retry. | Separate candidate references from validated quotes. Grade evidence against the original question. Rewrite once, then abstain on insufficient evidence. Check every claim before release. |
| `app/main.py` | Six endpoints. A static health response, unrestricted uploads, wildcard credentialed CORS, no application credential or explicit provider deadlines. Incomplete response models. | Keep the routes, add per-request limits, structured errors, readiness check, optional bearer gate and typed responses. The UI uses same-origin requests. |
| `app/static/index.html` | Hardcoded résumé prompts, fixed 768d label and an always-active indicator. Inserted user-controlled filenames into HTML attributes. Some HTTP failures appeared as blank answers. Loaded scripts from third parties. | Render filenames and answers as text, scope starter actions by ID, show connection and model state, expose cited passages and the execution trace. |

## Compatibility and limits

- Keep the existing Gemini embedding family and default dimension. Reuse the existing schema only when the embedding space matches. Matching dimensions alone cannot establish model identity.
- The original database has no tenant column, user accounts, conversation history, full-text index or embedding-model identifier. The implementation assumes a shared trusted corpus, stateless questions and cosine retrieval. A document filter narrows retrieval and provides no user isolation.
- There is no migration that overwrites stored vectors. For another model family or dimension, use a separate database, re-ingest the original files and switch traffic after validating retrieval.
- `POST /ingest` now returns 201. `GET /documents` returns up to 100 records per page. `POST /chat` retains `answer` and `sources` and adds metadata. Only verified claims receive sources. Use `retrieved` for candidate inspection.
- Existing files that failed decoding or lost chunks under the original importer cannot be reconstructed automatically. Compare the recorded chunk counts against stored rows before relying on an existing index.

```sql
SELECT d.id, d.filename, d.chunk_count AS recorded, count(c.id) AS stored
FROM documents d
LEFT JOIN document_chunks c ON c.document_id = d.id
GROUP BY d.id
HAVING d.chunk_count <> count(c.id);
```
