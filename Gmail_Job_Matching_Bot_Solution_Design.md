# Gmail Job Matching Bot — Detailed Solution Design

**Document status:** Updated for the restored December 9 matching baseline plus Strata Desktop API integration  
**Implementation:** Python single-module orchestration (`main.py`) with resume onboarding support  
**Persistence:** SQLite  
**Primary integrations:** Gmail API, local LLM endpoint (Strata Desktop / Ollama / Open WebUI), safe public job pages

## 1. Purpose and scope

The system automates first-pass discovery and assessment of job opportunities received through Gmail. It filters incoming mail, extracts job postings, enriches incomplete alerts from public posting pages, compares opportunities with a structured candidate profile, and sends a ranked HTML report.

The system is assistive. It does not submit applications, guarantee completeness of extraction, or predict hiring outcomes. Its match score is a heuristic.

This document describes the restored baseline and the Strata connectivity addition. The experimental scoring rewrite was not retained.

## 2. Design principles

- Local-first inference through the configured local model runtime.
- Evidence-grounded semantic assessment with explicit evidence references.
- Deterministic scoring remains available when semantic inference fails.
- Avoid repeated expensive model calls through SQLite caching.
- Avoid repeated work on duplicate postings by checking SQLite before semantic inference.
- Keep candidate facts and user-owned target-role preferences separate.
- Preserve source Gmail messages when processing fails.

## 3. Logical architecture

```mermaid
flowchart TB
  subgraph Gmail
    A[Inbox]
    B[Gmail API]
  end
  subgraph Intake
    C[Sender allowlist]
    D[MIME extraction + HTML links]
    E[Email classification]
    F[Job extraction]
    G[Safe concurrent URL enrichment]
  end
  subgraph CandidateData
    H[resume.pdf]
    I[resume_setup.py]
    J[profile.json]
    K[experience_knowledge_base.json]
    L[skill_aliases.json]
    M[target_roles.json]
  end
  subgraph Matching
    N[Exclusions + job key]
    O[SQLite duplicate lookup]
    P[Semantic cache lookup]
    Q[Evidence retrieval]
    R[LLM semantic evaluator]
    S[Evidence ID validation]
    T[Deterministic + semantic scoring]
  end
  subgraph Output
    U[Threshold + ranking]
    V[HTML report]
    W[SQLite commit]
    X[Gmail label + archive]
  end
  A --> B --> C --> D --> E --> F --> G --> N
  H --> I --> J
  I --> K
  I --> L
  M --> J
  J --> Q
  K --> Q
  L --> T
  N --> O
  O --> P
  P -->|Hit| T
  P -->|Miss| Q --> R --> S --> P
  S --> T
  T --> U --> V --> W --> X
```

## 4. Runtime components

| Component | Responsibility | Important behavior |
|---|---|---|
| Gmail API adapter | List/read/modify messages; send reports | Uses OAuth `gmail.modify` |
| Sender gate | Check configured exact senders and Dice sender fragment | Rejects before body parsing/LLM work |
| MIME parser | Extract plain text and HTML anchor destinations | Preserves link targets that may not appear in plain text |
| Email classifier | Identify supported job-alert category | Deterministic hints with LLM fallback |
| Job extractor | Convert email/page text into structured job objects | JSON-oriented LLM extraction |
| URL fetcher | Enrich job alerts from public URLs | Validates public destinations and uses bounded concurrency |
| Resume onboarding | Generate/synchronize candidate artifacts | Runs when resume changes or generated files are missing |
| Candidate evidence builder | Create traceable project/experience/skills/certification records | Limits evidence length and removes personal contact/location fields |
| Semantic evaluator | Assess role/experience fit and requirement coverage | Must cite valid supplied evidence IDs |
| Semantic cache | Persist validated assessments | SQLite table keyed by SHA-256 fingerprint |
| Scoring engine | Blend deterministic and semantic evidence | Produces score, breakdown and diagnostics |
| Report builder | Create HTML email | Sorts and reports qualifying new roles |
| SQLite state | Processed messages, reported jobs and semantic cache | Supports retry/deduplication/cache reuse |

## 5. LLM routing and model configuration

### 5.1 Routing behavior

The application selects the inference route in `ollama_chat()`:

1. If `OLLAMA_BASE_ON=true` and `STRATA_BASE_URL` is configured, send an OpenAI-compatible request to Strata Desktop.
2. If `OLLAMA_BASE_ON=true` and `STRATA_BASE_URL` is empty, use Ollama-native `/api/chat`.
3. If `OLLAMA_BASE_ON=false`, use the Open WebUI API path.

Strata requests use:
- `POST {STRATA_BASE_URL}/chat/completions`;
- `Authorization: Bearer {STRATA_API_KEY}`;
- model from `STRATA_MODEL`;
- OpenAI-style `messages`;
- `stream=false`;
- JSON response format when requested.

The Strata API integration addresses endpoint compatibility and authentication. It does not, by itself, prove a latency advantage over Ollama.

### 5.2 Current configured model

The supplied Strata environment example specifies:

`qwen4-35b-a3b-gsq-rco-iq3_xxs`

This identifier is an environment configuration value, not a fixed constant in the scoring engine. The active endpoint must expose the same model identifier.

### 5.3 Performance comparison discipline

Strata Desktop and direct Ollama are alternative ways to serve local inference. Performance depends on model artifact, quantization, runtime, GPU offload, context size, prompt length, concurrency and warm/cold state. No controlled benchmark is included in the source package.

A reproducible comparison should use identical prompts and job fixtures, then record:
- end-to-end wall-clock time;
- time to first token if available;
- generated tokens/sec;
- CPU and GPU utilization;
- peak VRAM/RAM;
- output validity and evidence-grounding quality;
- cache-hit rate and number of LLM calls.

## 6. Candidate data and removal of embedded skill lists

The candidate model is assembled from resume-derived and user-maintained files:

| Artifact | Purpose |
|---|---|
| `resume.pdf` | Source resume |
| `profile.json` | Structured candidate profile |
| `experience_knowledge_base.json` | Additional structured project/experience evidence |
| `skill_aliases.json` | Capability-family names and equivalent terms |
| `target_roles.json` | User-owned target titles, keywords, exclusions and preferences |

`load_profile()` can synchronize the resume, then loads `skill_aliases.json` dynamically. `SKILL_ALIASES` begins empty and is populated from the external JSON file. The scoring engine therefore does not require a large hand-maintained capability-family dictionary embedded in `main.py`.

Capability families group synonyms and product/version labels so related terms are not counted as independent capabilities. Requirement checks use family aliases as one evidence bridge, followed by exact/fuzzy phrase and token checks.

**Boundary:** deterministic code still contains general language normalization, a stop-word list, education-level/discipline interpretation, location preference aliases, and work-arrangement scoring. The change is specifically the removal/externalization of the large skill-family taxonomy, not the removal of all deterministic matching rules.

If `skill_aliases.json` is missing or invalid, capability-family matching may be disabled or profile loading may fail validation. Resume synchronization should therefore be part of deployment validation.

## 7. Semantic matching workflow

### 7.1 Evidence construction

The evidence builder extracts compact records from:
- projects;
- role-level experience/career history;
- professional summary;
- technical skills/core competencies;
- certifications.

Contact details and selected personal metadata are excluded. Each record receives an evidence ID such as `P01`, `E02`, `S03`, or `C04`.

### 7.2 Evidence retrieval

When the candidate history exceeds `SEMANTIC_MAX_EVIDENCE_ITEMS`, the system ranks records against the job title, summary, description and requirements using fuzzy token-set similarity. A bounded subset (default 14) is passed to the model.

### 7.3 Semantic prompt contract

The model is instructed to:
- use only supplied candidate evidence;
- cite one or more supplied evidence IDs for every requirement assessment;
- distinguish direct, transferable, partial and not-evidenced support;
- avoid inventing employers, projects, responsibilities, tools, years, credentials or outcomes;
- avoid inferring education credentials;
- return a strict JSON structure.

The response contains role fit, experience fit, requirement assessments, relevant projects, strengths, gaps and confidence.

### 7.4 Validation

The application validates evidence IDs against the supplied set and matches each model-returned requirement to an actual required/preferred item. Positive assessments without a valid evidence ID are downgraded to `not_evidenced`. Invalid assessment labels are normalized conservatively.

### 7.5 Deterministic fallback and score blend

The semantic assessment augments rather than replaces deterministic matching. Deterministic evidence includes:
- requirement-to-profile support;
- resume-derived capability-family overlap;
- TF-IDF/cosine text similarity;
- fuzzy title similarity against target roles;
- education requirement comparison;
- salary/location/work-arrangement signals.

Semantic role and experience scores are blended using `SEMANTIC_EXPERIENCE_BLEND`. Semantic requirement classifications contribute weighted values: direct, transferable, partial, or not evidenced. If the semantic call fails, the evaluator returns `None` and the deterministic matcher remains operational.

## 8. Semantic cache design

### 8.1 Storage

SQLite creates:

```sql
CREATE TABLE IF NOT EXISTS semantic_cache (
    cache_key TEXT PRIMARY KEY,
    assessment_json TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
```

### 8.2 Cache lifecycle

1. Exclusions are evaluated.
2. A normalized job key is generated.
3. Previously reported jobs are skipped.
4. A semantic cache key is computed.
5. If a cache row exists, the assessment JSON is loaded.
6. Otherwise semantic evaluation runs.
7. A valid non-null assessment is serialized and persisted.
8. The assessment is passed into `score_job()`.

This ordering avoids spending inference time on already-reported duplicate postings and avoids repeating semantic inference for identical job/profile evidence.

### 8.3 Cache key fields

The current cache key includes:
- `SEMANTIC_CACHE_VERSION`;
- `CHAT_MODEL` (`OLLAMA_CHAT_MODEL`);
- job title, company, summary, description, required/preferred skills and education requirements;
- compact candidate evidence records.

The payload is JSON-serialized with stable key ordering and hashed with SHA-256.

### 8.4 Cache invalidation caveat

The current key builder uses `CHAT_MODEL` rather than the effective model selected by the Strata route (`STRATA_MODEL`). If the Strata model changes while `OLLAMA_CHAT_MODEL` remains unchanged, the cache may reuse an assessment generated by a different model. A follow-up code change should fingerprint the active provider plus effective model ID and increment `SEMANTIC_CACHE_VERSION`.

## 9. Performance controls

| Optimization | Implementation | Expected effect |
|---|---|---|
| Duplicate-first gate | SQLite `reported_jobs` check before semantic evaluation | Avoids unnecessary semantic calls for known jobs |
| Semantic cache | Persistent SQLite `semantic_cache` | Reuses prior assessments for unchanged inputs |
| Evidence selection | Fuzzy ranking and maximum evidence item count | Limits prompt size and irrelevant context |
| Job text limit | `SEMANTIC_MAX_JOB_CHARS` | Bounds semantic prompt size |
| Concurrent page retrieval | `ThreadPoolExecutor` with `JOB_PAGE_FETCH_WORKERS` | Overlaps network waits for independent public job pages |
| Request timeout controls | Separate Strata timeout and Ollama timeout settings | Bounds stalled calls |
| Diagnostics | Cache-hit count and semantic LLM seconds | Makes repeated inference and latency visible |

The source does not provide measured speedup percentages. Report actual cache hit rates and elapsed times from logs rather than presenting estimates as benchmarks.

## 10. Data flow

```mermaid
sequenceDiagram
  autonumber
  participant Bot
  participant Gmail
  participant LLM as Strata / Ollama / Open WebUI
  participant Web as Public job pages
  participant DB as SQLite
  participant Mailbox as Report recipient

  Bot->>Gmail: List Inbox messages
  Gmail-->>Bot: Message IDs
  Bot->>Gmail: Fetch headers and MIME payload
  Bot->>Bot: Sender allowlist and MIME/link extraction
  Bot->>LLM: Classify and extract structured jobs
  LLM-->>Bot: Category and job JSON
  par Safe page enrichment
    Bot->>Web: Fetch eligible job pages concurrently
    Web-->>Bot: Page text
  end
  Bot->>Bot: Normalize and apply exclusions
  Bot->>DB: Check reported job key
  DB-->>Bot: New or duplicate
  alt New job
    Bot->>DB: Lookup semantic cache key
    alt Cache hit
      DB-->>Bot: Validated assessment JSON
    else Cache miss
      Bot->>Bot: Build and rank candidate evidence
      Bot->>LLM: Evidence-grounded semantic assessment
      LLM-->>Bot: JSON assessment with evidence IDs
      Bot->>Bot: Validate IDs and requirement labels
      Bot->>DB: Store validated assessment
    end
    Bot->>Bot: Deterministic + semantic score
    Bot->>Mailbox: Send ranked HTML report if threshold met
    Bot->>DB: Commit reported jobs and message
    Bot->>Gmail: Apply checked label and archive
  else Duplicate
    Bot->>Bot: Skip expensive semantic inference
  end
```

## 11. Persistence model

| Table | Key fields | Purpose |
|---|---|---|
| `processed_messages` | `message_id` primary key, category, processed timestamp | Tracks successfully processed messages |
| `reported_jobs` | `job_key` primary key, title, company, report timestamp | Prevents duplicate reports |
| `semantic_cache` | `cache_key` primary key, assessment JSON, created timestamp | Stores reusable semantic assessments |

## 12. Configuration reference

| Variable | Role |
|---|---|
| `OLLAMA_BASE_ON` | Chooses local direct route vs Open WebUI |
| `OLLAMA_BASE_URL` | Ollama endpoint |
| `OLLAMA_CHAT_MODEL` | Direct Ollama model; current semantic cache model field |
| `STRATA_BASE_URL` | Strata OpenAI-compatible API base URL |
| `STRATA_API_KEY` | Strata API key |
| `STRATA_MODEL` | Model served by Strata |
| `STRATA_TIMEOUT_SECONDS` | Strata HTTP timeout |
| `SEMANTIC_MATCHING_ENABLED` | Semantic matching switch |
| `SEMANTIC_EXPERIENCE_BLEND` | Semantic blend factor |
| `SEMANTIC_MAX_EVIDENCE_ITEMS` | Evidence context limit |
| `SEMANTIC_MAX_JOB_CHARS` | Job text limit |
| `SEMANTIC_CACHE_ENABLED` | Cache enablement |
| `SEMANTIC_CACHE_VERSION` | Cache namespace/version |
| `JOB_PAGE_FETCH_WORKERS` | Concurrent URL fetch worker count |
| `MIN_MATCH_SCORE` | Minimum qualifying score |
| `DB_PATH` | SQLite file |

## 13. Failure handling and operational behavior

- Sender not allowlisted: label as ignored and remove from Inbox.
- Classification returns other: mark checked according to current message state logic.
- Job extraction fails: leave source message in Inbox for retry.
- Semantic evaluation fails: log the failure and use deterministic scoring.
- Cache row is malformed: ignore the cache payload and recompute semantic assessment.
- Report send fails: do not commit successful report state; leave source message in Inbox.
- Dry run: do not send or commit new qualifying job history.

## 14. Security and privacy

- Keep API keys, OAuth files, resume/profile files, SQLite DB and logs out of Git.
- Treat Gmail content and resume evidence as personal information.
- Use local endpoints bound to loopback unless remote LAN access is explicitly required.
- Validate public URL destinations and apply network egress controls.
- Do not publish real email samples or personal contact data in tests or screenshots.

## 15. Known gaps and next steps

1. Fix semantic cache fingerprinting to use active provider and effective model ID, including `STRATA_MODEL`; bump cache version.
2. Add tests for Strata Bearer auth, Ollama fallback, Open WebUI routing, semantic cache hit/miss and invalidation.
3. Add repeatable performance benchmarks before publishing Ollama-vs-Strata speed claims.
4. Add tests that prove semantic claims cannot survive without valid evidence IDs.
5. Add evaluation fixtures for strong, transferable, weak and insufficiently documented job matches.
6. Improve cross-currency compensation normalization and sender-domain validation.

## 16. Release summary

This update documents the Strata Desktop OpenAI-compatible API route, the configured Qwen4 model, evidence-grounded semantic matching, persistent SQLite semantic caching, resume-driven capability-family aliases, duplicate-first inference gating and concurrent job-page retrieval. The matching baseline remains the restored December 9 behavior; the experimental scoring redesign is excluded.
