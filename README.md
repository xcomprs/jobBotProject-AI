# Local AI-Powered Gmail Job Matching Bot

A local-first job discovery and matching workflow built with **Python, Gmail API, SQLite, Ollama-compatible inference, Strata Desktop, and optional Open WebUI**.

The bot monitors Gmail Inbox messages from configured senders, classifies supported job alerts, extracts structured job postings with a local LLM, enriches postings from safe public URLs, evaluates opportunities against a resume-derived candidate evidence profile, and sends a ranked HTML report for new roles that meet a configurable threshold.

> **Portfolio positioning:** Applied AI • local LLM orchestration • semantic retrieval • explainable job matching • Gmail API integration • workflow automation.

## Latest update

This documentation describes the restored December 9 matching baseline with the subsequent Strata Desktop connectivity integration. It does not describe the experimental scoring redesign that was later rolled back.

### Highlights

- **Strata Desktop OpenAI-compatible API:** supports local Chat Completions requests using Bearer authentication.
- **Ollama compatibility:** supports direct Ollama-native `/api/chat` and optional Open WebUI routing.
- **Configured model:** `qwen4-35b-a3b-gsq-rco-iq3_xxs` is the model ID supplied in the Strata environment example. The model is configurable; it is not hard-coded as the universal default.
- **Evidence-grounded semantic matching:** evaluates job requirements against traceable resume, project, role, skills and certification evidence. The model must cite evidence IDs supplied in the prompt.
- **Persistent semantic cache:** stores validated semantic assessments in SQLite to avoid repeating the same LLM evaluation for unchanged job/profile inputs.
- **Resume-driven skill capability families:** aliases are loaded from `skill_aliases.json`, generated as part of resume synchronization, rather than maintaining a large fixed skill taxonomy inside the scoring code.
- **Concurrent job-page enrichment:** public job pages are fetched using a bounded thread pool.
- **Duplicate-first processing:** previously reported jobs are skipped before the expensive semantic evaluation stage.

## Architecture

```mermaid
flowchart TD
    A[Gmail Inbox] --> B[Sender allowlist]
    B -->|Rejected| C[Ignored label and archive]
    B -->|Allowed| D[MIME parsing and link extraction]
    D --> E[Email classification]
    E --> F[LLM job extraction]
    F --> G[Concurrent safe public-page enrichment]
    G --> H[Normalize job fields]
    H --> I[Hard exclusions and SQLite duplicate check]
    I -->|Duplicate / excluded| J[Skip expensive semantic inference]
    I -->|New candidate| K[Semantic cache lookup]
    K -->|Hit| L[Load cached evidence assessment]
    K -->|Miss| M[Select relevant candidate evidence]
    M --> N[Ollama / Strata / Open WebUI LLM]
    N --> O[Validate evidence IDs and assessment schema]
    O --> P[Persist semantic assessment]
    L --> Q[Deterministic + semantic scoring]
    P --> Q
    Q --> R[Threshold and ranking]
    R --> S[HTML email report]
    S --> T[SQLite history + Gmail label/archive]
```

## LLM connection modes

The application uses one routing function and supports three practical connection paths.

| Mode | Configuration | Request path | When to use |
|---|---|---|---|
| Strata Desktop | `OLLAMA_BASE_ON=true` and `STRATA_BASE_URL` set | OpenAI-compatible `/v1/chat/completions` with Bearer API key | Use the model/runtime exposed by Strata Desktop |
| Direct Ollama | `OLLAMA_BASE_ON=true`, `STRATA_BASE_URL` empty | Ollama-native `/api/chat` | Use Ollama directly |
| Open WebUI | `OLLAMA_BASE_ON=false` | Open WebUI API | Debugging, saved chats, or an Open WebUI-managed workflow |

**Important:** Strata Desktop is an alternative local inference gateway/runtime route, not a claim that Strata is inherently faster than Ollama. Actual throughput and latency depend on the model build, quantization, GPU offload, context length, runtime settings, and concurrent workload. The project has no controlled benchmark numbers in this release.

### Strata configuration

```dotenv
OLLAMA_BASE_ON=true
STRATA_BASE_URL=http://127.0.0.1:47831/v1
STRATA_API_KEY=YOUR_STRATA_LOCAL_API_KEY
STRATA_MODEL=qwen4-35b-a3b-gsq-rco-iq3_xxs
STRATA_TIMEOUT_SECONDS=900
```

Use the network endpoint only when the bot runs on another machine and the Strata API is deliberately exposed to that trusted LAN. Keep the API key private and out of source control.

### Ollama configuration

```dotenv
OLLAMA_BASE_ON=true
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_CHAT_MODEL=qwen3.5:9b
```

### Open WebUI configuration

```dotenv
OLLAMA_BASE_ON=false
OPEN_WEBUI_URL=http://localhost:3000
OPEN_WEBUI_API_KEY=YOUR_OPEN_WEBUI_API_KEY
```

## Model selection

The Strata example environment selects:

`qwen4-35b-a3b-gsq-rco-iq3_xxs`

The model name is supplied through `STRATA_MODEL`; direct Ollama uses `OLLAMA_CHAT_MODEL`. Keep the model identifier aligned with the model actually exposed by the selected endpoint. No throughput claim is made without repeatable measurements on the same prompts, context, hardware, and concurrency.

## Semantic matching design

The matching pipeline combines deterministic evidence checks with an LLM semantic assessment.

1. **Build candidate evidence records.** The application collects resume-derived projects, work history, professional summary, technical skills/competencies and certifications.
2. **Rank evidence for the job.** Fuzzy token similarity selects a bounded subset of evidence records (default maximum: 14) relevant to the job text.
3. **Ask the model for a structured assessment.** It evaluates role fit, experience fit and each required/preferred requirement as `direct`, `transferable`, `partial`, or `not_evidenced`.
4. **Require traceability.** The prompt supplies evidence IDs; the response is validated against those IDs. Positive claims without a valid evidence ID are downgraded.
5. **Blend with deterministic matching.** Existing requirement checks, capability-family overlap, TF-IDF/cosine similarity, role-title similarity, education and preference signals remain part of the score.
6. **Expose diagnostics.** Match output records whether semantic matching was used, semantic confidence, evidence counts and requirement assessments.

Semantic evaluation is an additional evidence-based pass. If the LLM call or response validation fails, the deterministic matcher remains available. Semantic output is not treated as an unquestionable truth.

## Removing hard-coded skill taxonomies

The capability-family dictionary is no longer intended to be manually maintained inside `main.py`.

- Resume synchronization produces `skill_aliases.json`.
- `load_profile()` reloads the family-to-alias mapping at runtime.
- Matching compares families rather than counting synonyms such as product/version/brand names as unrelated skills.
- Requirement checks can use those aliases to bridge equivalent wording between a job posting and the candidate's documented experience.
- If `skill_aliases.json` is absent, capability-family matching is disabled and a warning is logged.

This removes the need to edit a large hard-coded skill list in the scoring function. It does **not** remove every deterministic rule: generic text normalization, education-level interpretation, role/location preferences, and conservative evidence checks remain explicit code.

## Cache and performance strategy

### Semantic cache

SQLite creates a `semantic_cache` table containing a cache key and the serialized validated assessment.

The cache key is a SHA-256 hash of:
- semantic cache version;
- selected model identifier field in the current implementation;
- normalized job identity/content fields used for assessment;
- compact candidate evidence records.

When a matching key exists, the bot loads the assessment instead of calling the LLM again. This is especially useful during inbox rescans, retries, and repeated alerts that contain the same job content.

The cache is an optimization, not a replacement for matching. A cache miss still performs semantic evaluation; a cache failure should not invalidate deterministic scoring.

**Implementation note to address in a follow-up:** the current cache-key builder reads `CHAT_MODEL` (`OLLAMA_CHAT_MODEL`) rather than the effective `STRATA_MODEL` when Strata is selected. Before relying on cache invalidation across model changes, update the fingerprint to include the active provider and effective model ID, then bump `SEMANTIC_CACHE_VERSION`.

### Other performance controls

- **Deduplicate before semantic inference:** SQLite reported-job lookup occurs before semantic cache lookup/model evaluation.
- **Bounded evidence context:** only a limited number of relevant resume/project evidence records are sent to the model.
- **Bounded prompt size:** job text is truncated using `SEMANTIC_MAX_JOB_CHARS`.
- **Concurrent page fetch:** `JOB_PAGE_FETCH_WORKERS` controls the bounded worker pool (default 4).
- **Cache observability:** logs include cache hits and semantic LLM elapsed time.

### Ollama vs. Strata performance framing

The practical gain described here comes from the combination of a capable configured local model and reduced repeated inference—not from assuming one gateway is always faster. A fair benchmark should record cold/warm latency, tokens/sec, total processing time, GPU/CPU utilization, cache-hit rate, and output quality for the same job set and prompt settings.

## Candidate profile and resume onboarding

The resume onboarding flow can synchronize generated profile artifacts when `resume.pdf` changes or required artifacts are missing. The application can use:

- `profile.json` — candidate profile;
- `experience_knowledge_base.json` — structured project/experience evidence;
- `skill_aliases.json` — resume-derived capability families and aliases;
- `target_roles.json` — user-owned target roles, keywords, excluded titles/keywords and preferences.

Target-role configuration is deliberately separate from resume-derived data so a resume refresh does not overwrite user preferences.

## End-to-end processing

1. Query Inbox messages, optionally including checked messages for `--rescan`.
2. Check the sender allowlist before expensive processing.
3. Extract MIME content and preserve HTML anchor destinations.
4. Classify the email.
5. Extract job postings with the configured LLM.
6. Fetch safe public job pages concurrently when URLs are present.
7. Normalize extracted fields and apply configured exclusions.
8. Check SQLite for previously reported jobs.
9. Retrieve a cached semantic assessment or run semantic evaluation.
10. Combine semantic and deterministic evidence in `score_job()`.
11. Apply `MIN_MATCH_SCORE`, rank qualifying jobs and build the HTML report.
12. After a successful send, commit job/message history, label the source message and archive it.

## Operational commands

```powershell
# One normal scan
python main.py --once

# Recheck every Inbox message while retaining job deduplication
python main.py --rescan

# Preview without sending reports
python main.py --once --dry-run

# Clear processing history and checked labels, then scan
python main.py --reset
```

## Key configuration

| Variable | Purpose |
|---|---|
| `OLLAMA_BASE_ON` | Select local direct route (`true`) or Open WebUI (`false`) |
| `OLLAMA_BASE_URL` | Ollama native endpoint |
| `OLLAMA_CHAT_MODEL` | Direct Ollama model and current cache-key model field |
| `STRATA_BASE_URL` | Strata OpenAI-compatible `/v1` base URL |
| `STRATA_API_KEY` | Strata local API key |
| `STRATA_MODEL` | Model ID served by Strata |
| `STRATA_TIMEOUT_SECONDS` | Strata request timeout |
| `SEMANTIC_MATCHING_ENABLED` | Enable/disable semantic assessment |
| `SEMANTIC_EXPERIENCE_BLEND` | Blend factor for semantic role/experience signals |
| `SEMANTIC_MAX_EVIDENCE_ITEMS` | Maximum candidate evidence records per semantic prompt |
| `SEMANTIC_MAX_JOB_CHARS` | Maximum job text sent to semantic evaluation |
| `SEMANTIC_CACHE_ENABLED` | Enable/disable persistent semantic cache |
| `SEMANTIC_CACHE_VERSION` | Cache schema/logic version namespace |
| `JOB_PAGE_FETCH_WORKERS` | Bounded concurrent page-fetch workers |
| `MIN_MATCH_SCORE` | Minimum report threshold |
| `DB_PATH` | SQLite database path |

## Security and privacy

- Keep `.env`, Strata/Open WebUI API keys, Gmail OAuth credentials, `token.json`, resume/profile artifacts, databases and logs out of public Git.
- Gmail OAuth uses the `gmail.modify` scope.
- Local inference keeps prompts on the configured local endpoint, but verify the endpoint and any telemetry/network behavior of the chosen runtime.
- URL fetching includes public-address checks; network egress restrictions remain advisable.
- Treat resume evidence and email content as personal data.
- Review the original job posting before applying.

## Known limitations and follow-up engineering

1. Update the semantic cache fingerprint to use the effective provider/model identifier (especially `STRATA_MODEL`) and bump the cache version.
2. Add automated tests for provider routing, cache hit/miss/invalidation, evidence-ID validation and deterministic fallback.
3. Benchmark Ollama and Strata with identical model artifacts, prompts, context and hardware before publishing performance comparisons.
4. Add currency-aware salary normalization if cross-currency ranking is required.
5. Continue improving sender-domain validation and canonical job identity.
6. Add a labeled relevance dataset and user feedback loop to evaluate ranking quality.

## Portfolio summary

Built a local AI-powered Gmail job discovery and matching system that combines Gmail API automation, resume-driven candidate evidence, local LLM inference, semantic requirement assessment, explainable scoring, persistent semantic caching, concurrent job-page enrichment and SQLite deduplication. The solution uses evidence IDs to keep semantic claims traceable and falls back to deterministic matching when semantic evaluation is unavailable.
