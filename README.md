# Local AI-Powered Gmail Job Matching Bot

A local-first job discovery and matching workflow built with **Python, Gmail API, SQLite, Ollama, and Open WebUI**.

The application monitors Gmail Inbox messages from a configured sender allowlist, classifies supported job-alert emails, extracts structured job postings with an LLM, optionally enriches postings from safe public URLs, evaluates each role against a candidate profile, and emails a ranked HTML report for new opportunities that meet a configurable match threshold.

> **Portfolio positioning:** Applied AI + enterprise API integration + workflow automation + information retrieval + explainable ranking.

## The problem this project addresses

Job searches generate repetitive alert emails, duplicate postings, inconsistent job descriptions, and substantial manual effort comparing requirements against an individual's experience. This project automates the first-pass review so that the candidate can focus attention on potentially relevant opportunities.

## Key benefits

- **Automated email triage:** checks incoming messages and filters unsupported senders before body parsing or LLM processing.
- **Personalized job matching:** evaluates postings against a structured candidate profile, including skills, experience evidence, target roles, and preferences.
- **Explainable match results:** reports a score, matched skills, matched and missing requirements, and confidence diagnostics.
- **Duplicate reduction:** persists reported-job fingerprints in SQLite.
- **Local model options:** supports direct Ollama inference or Open WebUI as the LLM gateway and debugging interface.
- **Human-in-the-loop workflow:** sends recommendations for review; it does not automatically apply to jobs.
- **Operational controls:** Gmail labels, dry-run, rescan, reset, logging, and scheduled execution.

The match score is a heuristic ranking aid. It is **not** an employer ATS score, a probability of receiving an interview, or a hiring guarantee.

## Architecture

```mermaid
flowchart TD
    A[Incoming Gmail Inbox] --> B[Gmail API: list and get message]
    B --> C[Parse From header]
    C --> D{Sender allowlisted?}
    D -- No --> E[Apply Ignored label]
    E --> F[Remove INBOX label]
    D -- Yes --> G[Extract MIME body]
    G --> H[Classify email]
    H --> I{Supported category?}
    I -- No --> J[Apply checked label and record message]
    I -- Yes --> K[LLM job extraction]
    K --> L[Optional safe public-page enrichment]
    L --> M[Normalize extracted job fields]
    M --> N[Load candidate profile]
    N --> O[Weighted scoring and confidence]
    O --> P[SQLite duplicate check and score threshold]
    P --> Q{New qualifying job?}
    Q -- No --> R[Leave source message in Inbox for review]
    Q -- Yes --> S[Build HTML report]
    S --> T{Dry run?}
    T -- Yes --> U[Do not send; leave source in Inbox]
    T -- No --> V[Send report through Gmail API]
    V --> W[Commit job and message records]
    W --> X[Apply checked label]
    X --> Y[Archive source message]
```

### Main components

| Component | Responsibility |
|---|---|
| Gmail API | Read Inbox messages, manage labels, archive messages, and send reports |
| Sender allowlist | Allows three configured exact sender addresses plus the Dice sender-fragment rule |
| MIME parser | Extracts text from plain-text and HTML message parts |
| Email classifier | Uses deterministic hints, then LLM classification fallback |
| Job extractor | Extracts structured job data; can enrich from safe public job URLs |
| URL safety checks | Restrict enrichment to HTTP(S) and reject localhost/private/non-global destinations |
| Candidate profile | Supplies skills, experience, target roles, and location preferences |
| Matching engine | Calculates normalized weighted score and match diagnostics |
| SQLite | Stores processed message IDs and reported-job keys |
| Report builder | Creates a sorted HTML email with role details and match evidence |
| Ollama / Open WebUI | Provides LLM inference; Open WebUI mode also creates saved chats for debugging |

## End-to-end data flow

1. **Find Inbox messages.** Normal mode queries `in:inbox -label:JOB_MATCHER_CHECKED`. `--rescan` queries all Inbox messages, while SQLite job de-duplication remains active.
2. **Check the sender.** The `From` address is parsed and compared with the allowlist. Non-allowlisted messages are labelled `Ignored` and removed from Inbox before body parsing or LLM work.
3. **Extract and classify.** Allowed messages are parsed for subject and MIME body. Deterministic hints identify common alert sources; an LLM fallback classifies remaining messages.
4. **Extract job postings.** The LLM returns structured job fields. If an eligible public job URL is present, the page may be fetched and used as additional context.
5. **Normalize and score.** Job details are compared with the candidate profile. Missing job data is excluded from selected scoring denominators rather than automatically treated as a mismatch.
6. **Deduplicate and filter.** A SHA-256 key is created from normalized title, company, application URL, and source URL. Only new jobs meeting `MIN_MATCH_SCORE` are report candidates.
7. **Send and commit.** Qualifying jobs are sorted and sent in an HTML report. After a successful send, job/message history is committed, the checked label is applied, and the source message is archived.
8. **Preserve review cases.** Extraction failures, dry runs, and messages containing only duplicates/below-threshold jobs remain in Inbox according to the state rules below.

## Matching and ranking model

The source defines these base weights (the active dimensions are normalized to 100 when a job does not provide enough information for a dimension):

| Dimension | Base weight |
|---|---:|
| Required skills / requirements | **37.5** |
| Skill-family overlap | **25** |
| Role alignment | 15 |
| Experience similarity | 20 |
| Preferred skills | 8 |
| Education | **6** |
| Salary fit | **8** |
| Location | 4 |
| Work arrangement | 3 |
| **Total base weight** | **126.5** |

Required skills and skill-family overlap were increased by 25% relative to the previous 30 and 20 weights. Education and salary are new scoring dimensions. The score is normalized over the dimensions for which the posting and candidate profile provide usable evidence.

### Scoring approach

- **Required and preferred requirements:** checked against text evidence in the candidate profile. The optional semantic evaluator can additionally classify supported requirements as direct, transferable, partial, or not evidenced, but only when it cites supplied evidence IDs.
- **Skill-family overlap:** related terms and product aliases are grouped into capability families to avoid counting synonyms as separate capabilities.
- **Role alignment:** combines TF-IDF similarity with fuzzy comparison between the job title and configured target roles; the semantic evaluator can contribute a bounded role-fit signal.
- **Experience similarity:** combines TF-IDF similarity, documented capability-family coverage, and (when available) the LLM's evidence-based experience-fit assessment.
- **Education:** compares explicitly extracted education requirements with education recorded in the candidate profile / experience knowledge base. Missing education information is not treated as proof of a missing qualification.
- **Salary:** compares disclosed compensation with configurable targets. Salary of at least `$125,000/year` or `$70/hour` is flagged for priority ordering. Stated currency is not converted, so configure thresholds in the same currency used by the postings.
- **Location:** uses configured location preferences and aliases. A missing location is treated neutrally; remote location text receives a positive score.
- **Work arrangement:** Remote = 1.00, Hybrid = 0.85, Onsite = 0.65, Unknown/default = 0.65.

The implementation normalizes the result across dimensions for which the job provides usable evidence. The required-skills dimension is omitted if no requirements are supplied; preferred skills are omitted if none are supplied; experience similarity is omitted when job description plus summary text is shorter than 100 characters.

### Evidence-based semantic experience evaluation

When `SEMANTIC_MATCHING_ENABLED=true` (default), the bot makes one additional LLM request per extracted job. The evaluator receives a compact job description and a bounded set of candidate evidence records from `experience_knowledge_base.json` and `profile.json`.

It returns:
- Direct, transferable, partial, or not-evidenced assessments for required and preferred criteria.
- Evidence IDs that point back to supplied candidate project/experience records.
- Role-fit and experience-fit estimates, plus relevant project evidence, strengths and gaps.

The code validates returned evidence IDs and requirement names. A positive requirement assessment without a valid evidence ID is downgraded to `not_evidenced`. Direct and transferable matches contribute to requirement scoring (transferable evidence receives partial credit); partial matches are shown separately. The semantic experience estimate is blended with the existing deterministic experience score. If Ollama/Open WebUI fails or returns invalid JSON, the bot logs a warning and falls back to deterministic scoring instead of stopping the Gmail workflow.

The included `experience_knowledge_base.json` is a structured project-history supplement curated from the CV supplied for this project. It does not overwrite `profile.json`. `EXPERIENCE_KB_PATH` can point to another file. Review and update the knowledge base as responsibilities, projects, dates, and outcomes change.

### Confidence indicator

| Confidence | Current rule |
|---|---|
| High | Description has at least 500 characters and at least two required items |
| Medium | Description has at least 250 characters, or summary has at least 150 characters, or at least two required items |
| Low | Otherwise |

Confidence describes the amount of job-posting evidence available. It is not confidence in a hiring outcome.

## Gmail message state rules

| Condition | Gmail behavior | SQLite behavior |
|---|---|---|
| Sender not allowlisted | Add `Ignored`; remove `INBOX` | No processing record |
| Allowed sender classified as `other` | Add `JOB_MATCHER_CHECKED`; leave in Inbox | Record processed message |
| Extraction returns `None` (failure) | Leave in Inbox and unlabelled for retry | No success record |
| Valid alert returns no jobs | Add checked label; leave in Inbox | Record processed message |
| New qualifying jobs; report sent | Add checked label and archive source | Store job keys and message record |
| Dry run with qualifying jobs | Do not send; leave in Inbox | Do not commit new job/message records |
| All extracted jobs are duplicates or below threshold | Leave in Inbox and unlabelled for review | No processed-message commit |
| Processing/report exception | Leave in Inbox for retry | No success commit |

**Operational implication:** duplicate-only and below-threshold messages remain unlabelled in Inbox and can be evaluated again in later scans. This is current behavior, not a claim that they are permanently discarded.

## Sequence diagrams

### Successful processing of an allowlisted job alert

```mermaid
sequenceDiagram
    autonumber
    participant S as Scheduler / main.py
    participant G as Gmail API
    participant L as Ollama or Open WebUI
    participant P as Public job page
    participant D as SQLite
    participant R as Report recipient

    S->>G: List Inbox messages
    G-->>S: Message IDs
    S->>G: Get message headers and MIME payload
    G-->>S: Message content
    S->>S: Check From address allowlist
    S->>L: Classify email
    L-->>S: Category JSON
    S->>L: Extract job fields
    L-->>S: Structured job data
    opt Safe public URL available
        S->>P: Fetch public job page
        P-->>S: Page content
        S->>L: Enrich/extract from page
        L-->>S: Updated job fields
    end
    S->>S: Compare job with candidate profile
    S->>D: Check generated job key
    D-->>S: New or duplicate
    alt New job meets threshold
        S->>R: Send HTML report via Gmail
        R-->>S: Gmail send accepted
        S->>D: Store reported jobs and message
        S->>G: Apply checked label
        S->>G: Remove INBOX label (archive)
    else No qualifying new job
        S->>S: Keep source message in Inbox
    end
```

### Non-allowlisted sender

```mermaid
sequenceDiagram
    autonumber
    participant B as Bot
    participant G as Gmail API

    B->>G: Get message headers
    G-->>B: From header
    B->>B: Parse sender and check allowlist
    B->>G: Add Ignored label + remove INBOX
    G-->>B: Modification accepted
    Note over B: No body extraction, classification, or LLM call
```

## Use cases

| ID | Use case | Expected result |
|---|---|---|
| UC-01 | Process an allowlisted job alert | Classify, extract, score, deduplicate, and report qualifying new roles |
| UC-02 | Ignore an unrelated sender | Apply `Ignored` and remove from Inbox before LLM processing |
| UC-03 | Extract multiple postings from one alert | Extract up to `MAX_JOBS_PER_EMAIL` jobs |
| UC-04 | Enrich a job from a public page | Fetch eligible safe HTTP(S) page content for additional extraction context |
| UC-05 | Rank a job against the candidate profile | Calculate normalized score, matched skills, missing requirements, and confidence |
| UC-06 | Prevent repeated recommendations | Compare SHA-256 job key with SQLite `reported_jobs` |
| UC-07 | Preview a run | Use `--dry-run`; do not send the report or commit qualifying jobs |
| UC-08 | Recheck Inbox | Use `--rescan`; bypass checked-label filter but retain job de-duplication |
| UC-09 | Reset processing history | Use `--reset`; clear SQLite history and remove checked labels from Inbox |
| UC-10 | Run periodically | Use built-in interval loop or external scheduler with `--once` |

## LLM integration modes

Set `OLLAMA_BASE_ON` in the environment:

- `true`: direct request to Ollama at `OLLAMA_BASE_URL` (default `http://localhost:11434`).
- `false`: Open WebUI mode at `OPEN_WEBUI_URL` (default `http://localhost:3000`) using `OPEN_WEBUI_API_KEY`.

The configured chat model defaults to `qwen3.5:9b`; set `OLLAMA_CHAT_MODEL=qwen4:35b-a3b-q4_K_M` to use your current Qwen4 model. Direct Ollama requests set `num_ctx` using `OLLAMA_NUM_CTX` (default `8192`). `OLLAMA_EMBED_MODEL` remains declared but the current matching path does not call an embedding endpoint. Deterministic similarity uses scikit-learn TF-IDF/cosine similarity and RapidFuzz; the semantic pass uses the configured chat model.

## Configuration

| Environment variable | Purpose / source default |
|---|---|
| `OLLAMA_BASE_ON` | `false` selects Open WebUI; `true` selects direct Ollama |
| `OLLAMA_BASE_URL` | `http://localhost:11434` |
| `OPEN_WEBUI_URL` | `http://localhost:3000` |
| `OPEN_WEBUI_API_KEY` | Required in Open WebUI mode |
| `OLLAMA_CHAT_MODEL` | `qwen3.5:9b` (set to your installed Qwen4 tag) |
| `OLLAMA_NUM_CTX` | `8192` |
| `SEMANTIC_MATCHING_ENABLED` | `true` enables one evidence-based LLM evaluation per job |
| `SEMANTIC_EXPERIENCE_BLEND` | `0.45` (bounded blend of semantic experience estimate) |
| `SEMANTIC_MAX_EVIDENCE_ITEMS` | `14` |
| `SEMANTIC_MAX_JOB_CHARS` | `4500` |
| `EXPERIENCE_KB_PATH` | `experience_knowledge_base.json` beside `profile.json` |
| `OLLAMA_EMBED_MODEL` | `nomic-embed-text` (declared; not used by current scoring path) |
| `OLLAMA_TIMEOUT_SECONDS` | `999` |
| `GMAIL_LABEL` | `JOB_MATCHER_CHECKED` |
| `IGNORED_LABEL` | `Ignored` |
| `MIN_MATCH_SCORE` | `55` |
| `MAX_JOBS_PER_EMAIL` | `20` |
| `DB_PATH` | `job_matcher.sqlite3` |
| `PROFILE_PATH` | `profile.json` |
| `GMAIL_TOKEN_FILE` | `token.json` |
| `GMAIL_CREDENTIALS_FILE` | `credentials.json` |
| `REPORT_TO` | Defaults to a personal email in the current source; override before sharing |
| `DRY_RUN` | `false` |
| `CHECK_INTERVAL_SECONDS` | `3600` (one hour) |

### Current sender allowlist

The current source allows these exact addresses:

- `no-reply@adzuna.ca`
- `jobalerts-noreply@linkedin.com`
- `donotreply@jobalert.indeed.com`

It also allows any parsed sender address containing `user.dice.com`. This is a substring test, not strict domain-suffix validation. Although the classifier has categories for Jobright and recruiter messages, those categories do not override the sender allowlist.

## Running the application

```powershell
# One normal scan, then exit
python main.py --once

# Scan all Inbox messages; SQLite job deduplication remains active
python main.py --rescan

# Do not send reports during this run
python main.py --once --dry-run

# Destructive reset of SQLite history and checked labels, then scan
python main.py --reset

# Without a one-shot mode, run repeatedly (default interval: 1 hour)
python main.py
```

For a 30-minute Windows Task Scheduler schedule, run `python main.py --once` every 30 minutes. This is an external scheduling configuration; the application's own default loop is one hour.

## Security, privacy, and responsible use

- Gmail OAuth uses the `gmail.modify` scope, which permits reading and modifying messages and sending reports.
- Keep `.env`, OAuth credentials, refresh tokens, API keys, profile data, SQLite databases, logs, and real email samples out of public source control.
- The sender allowlist is a workflow gate, not proof of sender authenticity.
- The Dice sender check should be tightened to strict domain validation before production use.
- URL checks provide defense-in-depth against local/private destinations; use network egress controls for stronger SSRF protection.
- Candidate profile and email content may contain personal information. Use a private repository and sanitized test fixtures.
- Always review the original job posting before making an application decision.

### Suggested `.gitignore`

```gitignore
.env
.env.*
!.env.example
credentials.json
token.json
profile.json
job_matcher.sqlite3*
*.db
*.log
__pycache__/
.venv/
venv/
dist/
build/
```

## Current limitations and future improvements

### Current implementation considerations

- Sender allowlist is hard-coded in `main.py`; the Dice rule is a substring check.
- Job de-duplication key includes application/source URLs, so URL variations can result in different keys for the same posting.
- Duplicate-only and below-threshold messages remain unlabelled in Inbox and may be reprocessed.
- `--reset` deletes history and may cause previously reported jobs to be sent again.
- Classification and extraction quality depend on LLM output and source content.
- Match score is a heuristic, not a calibrated probability or employer ATS score.
- The supplied implementation is a single Python module; a test suite was not present in the supplied source.

### Roadmap

1. Move sender rules into validated configuration and enforce strict domain matching.
2. Add unit/integration tests with mocked Gmail, LLM, and HTTP services.
3. Split Gmail, extraction, scoring, persistence, and reporting into maintainable modules.
4. Add structured JSON logs, metrics, and run summaries.
5. Improve canonical job identity with stable posting IDs and normalized company/title/location.
6. Add safer reset confirmation, database backup, and retention policies.
7. Create a labeled evaluation dataset for extraction and ranking quality.
8. Capture user relevance feedback to tune scoring weights transparently.
9. Add regression tests for semantic evidence validation and score normalization.
10. Pin dependencies and document reproducible setup and deployment.

## Portfolio highlights

This project demonstrates:

- **Enterprise integration:** Gmail API, OAuth 2.0, HTTP APIs, and external content retrieval.
- **Applied AI engineering:** LLM-based classification and structured extraction, evidence-grounded semantic job matching, JSON validation, retry handling, and local model orchestration.
- **Information retrieval:** TF-IDF, cosine similarity, fuzzy matching, capability taxonomies, and weighted ranking.
- **Data engineering:** MIME parsing, normalization, SQLite persistence, deterministic fingerprints, and de-duplication.
- **Workflow automation:** Gmail labels, message state transitions, dry-run, retries, and scheduled execution.
- **Security awareness:** sender gating, OAuth credential handling, URL validation, and local-first inference options.

### LinkedIn portfolio description

> Designed and developed a local AI-powered Gmail job-matching automation using Python, Gmail API, SQLite, Ollama, and Open WebUI. The solution filters incoming job-alert emails, extracts structured job data with an LLM, enriches postings from safe public URLs, and ranks opportunities against a configurable candidate profile using explainable weighted scoring, TF-IDF similarity, fuzzy matching, capability-family analysis, and evidence-grounded LLM evaluation of project experience. It includes sender allowlisting, duplicate detection, Gmail label/state management, dry-run support, and automated HTML reporting. The project showcases API integration, applied AI, data processing, workflow automation, and privacy-conscious local model orchestration.

## Suggested repository layout

```text
gmail-job-matcher/
├── main.py
├── README.md
├── requirements.txt
├── .env.example
├── profile.example.json
├── experience_knowledge_base.json
├── docs/
│   └── Gmail_Job_Matching_Bot_Solution_Design.docx
├── tests/
│   └── (recommended automated tests)
└── .gitignore
```

## Disclaimer

This is a personal portfolio project and an assistive job-discovery tool. Extracted information may be incomplete or incorrect. The score is a heuristic estimate of profile-to-posting alignment, not an ATS result or hiring prediction. The user remains responsible for reviewing the original posting and deciding whether to apply.

## Performance optimizations (December 2026)

The optimized build adds the following behavior without changing match-score weights,
semantic blend, salary thresholds, education scoring, or the configured LLM model:

- **Early duplicate filtering:** jobs already present in `reported_jobs` are skipped
  before semantic inference.
- **Persistent semantic cache:** validated semantic assessments are stored in the
  existing SQLite database (`semantic_cache`). Cache keys include the normalized job
  content, the complete candidate evidence set, model name, and cache version. This
  avoids repeat LLM calls for unchanged job descriptions and candidate evidence.
- **Relevant evidence retrieval:** all project and career-history records are retained
  as candidates; the most relevant records for each job are selected for the prompt,
  instead of always taking the first records in profile order.
- **Concurrent page retrieval:** up to four public job pages are fetched concurrently
  by default. Prompt ordering remains deterministic. Ollama requests are not run in
  parallel, avoiding additional VRAM/RAM contention on machines running larger models.
- **Performance logging:** logs include page-fetch duration, semantic LLM time,
  duplicate skips, cache hits, and total message-processing time.

New optional `.env` settings (also shown in `connection_modes.env.example`):

```dotenv
SEMANTIC_CACHE_ENABLED=true
SEMANTIC_CACHE_VERSION=2
JOB_PAGE_FETCH_WORKERS=4
```

The SQLite cache is created automatically on startup. No database reset or Gmail
re-authentication is required. To force semantic reassessment after changing evaluation
logic, increment `SEMANTIC_CACHE_VERSION` (for example, from `2` to `3`). Set
`SEMANTIC_CACHE_ENABLED=false` to disable cache reads/writes. Existing deterministic
scoring and semantic-failure fallback remain unchanged.

## Resume-driven onboarding (zero-code candidate setup)

The matcher can build its candidate data from a PDF resume. Add `resume.pdf` to the project root, configure the Strata local API connection in `.env`, and edit `target_roles.json` to control the roles you want to discover. You do not need to edit Python source code.

### First-time setup

1. Install the existing project dependencies and the PDF parser:

   ```powershell
   pip install pypdf
   ```

2. Copy `.env.resume.example` settings into your `.env` and set `STRATA_API_KEY` to the local API key configured in Strata Desktop. Do not commit `.env` or the key.
3. Copy `target_roles.example.json` to `target_roles.json` and customize titles, keywords, exclusions, locations, and work arrangements.
4. Put your own `resume.pdf` in the project root.
5. Generate the candidate files:

   ```powershell
   python resume_setup.py --sync
   ```

6. Start the normal matcher:

   ```powershell
   python main.py --once
   ```

When `RESUME_AUTO_SYNC=true` (default), the matcher checks the resume hash before loading the profile. Strata extraction runs only when the PDF has changed or one of the generated artifacts is missing. It does not call Strata on every job-scan cycle when the resume is unchanged.

### Generated and user-managed files

| File | Owner | Purpose |
|---|---|---|
| `resume.pdf` | User | Source resume; never modified |
| `profile.json` | Generated | Candidate metadata, summary, skills, education, certifications, work history, and projects |
| `experience_knowledge_base.json` | Generated | Structured work history, projects, education, and certifications used as matching evidence |
| `skill_aliases.json` | Generated | Resume-grounded capability families, synonyms, abbreviations, and ecosystem aliases |
| `target_roles.json` | **User-managed** | Target roles, positive keywords, excluded titles/keywords, location and work-arrangement preferences |
| `.resume_hash` | Generated | SHA-256 of the source PDF; prevents unnecessary regeneration |

Resume synchronization never writes to `target_roles.json`. Edit that file independently at any time. `keywords` contribute to role-alignment text; `excluded_titles` and `excluded_keywords` reject matching postings before semantic inference. Existing `profile.json` target roles remain a backwards-compatible fallback only when no separate target-role configuration is loaded.

### Updating the resume

Replace `resume.pdf`, then run `python resume_setup.py --sync` or let the next matcher run detect the changed SHA-256. To force regeneration without changing the PDF:

```powershell
python resume_setup.py --force
```

The hash marker is written only after all generated JSON files have been validated and saved. A failed extraction does not update the marker, so the next run can retry. The output JSON files are written atomically. Review generated candidate data before using it; an LLM can omit or misinterpret resume content.

### Strata connection

Resume parsing uses Strata Desktop's OpenAI-compatible Chat Completions endpoint. Defaults are `http://127.0.0.1:47831/v1` and model `qwen4-35b-a3b-gsq-rco-iq3_xxs`; override them with `STRATA_BASE_URL` and `STRATA_MODEL` if your Strata configuration differs. `STRATA_API_KEY` is read from the environment and must not be hard-coded. This resume-generation integration is separate from the job-matching inference provider already configured through `OLLAMA_BASE_ON` / Open WebUI settings.

For a remote setup, use the Strata network endpoint only if it is reachable from the machine running the matcher, and protect it with appropriate network controls. Do not expose the local inference API directly to the public internet.

### PDF limitations and privacy

- `pypdf` extracts selectable PDF text. Scanned/image-only resumes require OCR before setup.
- Resume contents are sent to the configured local Strata API for extraction. Keep the API local/private and use a private repository.
- The parser asks the model to leave unsupported facts empty; still review `profile.json`, `experience_knowledge_base.json`, and `skill_aliases.json` for accuracy.
- Citizenship and security-clearance fields are extracted only when explicitly stated. Missing values remain blank; the model must not infer them.
- Never commit a real resume, generated personal profile, `.resume_hash`, `.env`, Strata keys, Gmail OAuth files, or the SQLite database.

### Resume setup command reference

| Command | Behavior |
|---|---|
| `python resume_setup.py --sync` | Generate only if resume changed or generated artifacts are missing |
| `python resume_setup.py --force` | Force regeneration from the current PDF |
| `python main.py --once` | Automatically checks/synchronizes resume data, then performs one mailbox scan |
| `python main.py --dry-run --once` | Synchronizes if needed and performs a scan without sending reports |

