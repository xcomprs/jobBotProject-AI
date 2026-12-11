from __future__ import annotations



import argparse

import base64

import html
import hashlib

import json

import logging

import os

import re

import socket
import sys

import sqlite3

import time
import shutil
from concurrent.futures import ThreadPoolExecutor
import uuid

from datetime import datetime, timezone

from dataclasses import dataclass

from email.utils import parseaddr

from typing import Any

from urllib.parse import urljoin, urlparse, parse_qs, unquote

from ipaddress import ip_address
from pathlib import Path



import requests

import trafilatura

from bs4 import BeautifulSoup

from dotenv import load_dotenv

from google.auth.transport.requests import Request

from google.oauth2.credentials import Credentials

from google_auth_oauthlib.flow import InstalledAppFlow

from googleapiclient.discovery import build

from googleapiclient.errors import HttpError

from rapidfuzz import fuzz

from sklearn.feature_extraction.text import TfidfVectorizer

from sklearn.metrics.pairwise import cosine_similarity



load_dotenv()

# Keep Windows console output UTF-8-safe (including log-rotation status messages).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")



LOG_FILE = "job-matcher.log"
DESTINATION_FOLDER = "logs"                                                                          



for handler in logging.root.handlers[:]:

    logging.root.removeHandler(handler)



# Rotate the log file if it already exists

if os.path.exists(LOG_FILE):

    try:

        # Create a timestamped log file

        timestamp = time.strftime("%Y%m%d_%H%M%S")

        new_log_file = f"job-matcher_logs_{timestamp}.log"



        # Rename the old log file
        os.rename(LOG_FILE, new_log_file)
        os.makedirs(DESTINATION_FOLDER, exist_ok=True)
        destination = os.path.join(DESTINATION_FOLDER, new_log_file)
        shutil.move(new_log_file, destination)
                                                      

        print(f"[OK] Renamed existing log file '{LOG_FILE}' to '{new_log_file}'")

    except PermissionError:

        print("[ERROR] PermissionError: The log file is being used by another process.")      





logging.basicConfig(

    filename=LOG_FILE,

    level=logging.INFO, 

    format="%(asctime)s %(levelname)s %(message)s",

    datefmt="%Y-%m-%d %H:%M:%S",

    )

log = logging.getLogger("gmail-job-matcher")



SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]

OLLAMA_BASE_ON = os.getenv("OLLAMA_BASE_ON", "false").strip().lower() in {"1", "true", "yes", "on"}
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
OPEN_WEBUI_URL = os.getenv("OPEN_WEBUI_URL", "http://localhost:3000").rstrip("/")
OPEN_WEBUI_API_KEY = os.getenv("OPEN_WEBUI_API_KEY", "").strip()
                            
                      
                               
             

                                                        

                         
                   
                                   
 

                                                                


CHAT_MODEL = os.getenv("OLLAMA_CHAT_MODEL", "qwen3.5:9b")
# Optional OpenAI-compatible Strata Desktop endpoint. When configured and
# OLLAMA_BASE_ON=true, Strata takes precedence over the Ollama-native adapter.
STRATA_BASE_URL = os.getenv("STRATA_BASE_URL", "").strip().rstrip("/")
STRATA_API_KEY = os.getenv("STRATA_API_KEY", "").strip()
STRATA_MODEL = os.getenv("STRATA_MODEL", "").strip()
STRATA_TIMEOUT_SECONDS = max(30, int(os.getenv("STRATA_TIMEOUT_SECONDS", "900")))
OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "8192"))

# Semantic evaluation is an additional evidence-based pass. If it fails, the
# deterministic matcher remains fully operational.
SEMANTIC_MATCHING_ENABLED = os.getenv("SEMANTIC_MATCHING_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}
SEMANTIC_EXPERIENCE_BLEND = min(0.75, max(0.0, float(os.getenv("SEMANTIC_EXPERIENCE_BLEND", "0.45"))))
SEMANTIC_MAX_EVIDENCE_ITEMS = max(4, min(30, int(os.getenv("SEMANTIC_MAX_EVIDENCE_ITEMS", "14"))))
SEMANTIC_MAX_JOB_CHARS = max(2000, min(12000, int(os.getenv("SEMANTIC_MAX_JOB_CHARS", "4500"))))
SEMANTIC_CACHE_ENABLED = os.getenv("SEMANTIC_CACHE_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}
SEMANTIC_CACHE_VERSION = os.getenv("SEMANTIC_CACHE_VERSION", "3")
JOB_PAGE_FETCH_WORKERS = max(1, min(8, int(os.getenv("JOB_PAGE_FETCH_WORKERS", "4"))))

EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")

TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT_SECONDS", "999"))

GMAIL_LABEL = os.getenv("GMAIL_LABEL", "JOB_MATCHER_CHECKED")
IGNORED_LABEL = os.getenv("IGNORED_LABEL", "Ignored")

ALLOWED_SENDER_ADDRESSES = {
    "no-reply@adzuna.ca",
    "jobalerts-noreply@linkedin.com",
    "donotreply@jobalert.indeed.com",
}
DICE_SENDER_DOMAIN_FRAGMENT = "user.dice.com"

MIN_SCORE = float(os.getenv("MIN_MATCH_SCORE", "55"))

# Compensation targets for match scoring and report ordering. Values assume the
# job's stated currency is comparable to the candidate's target currency.
SALARY_PRIORITY_ANNUAL = float(os.getenv("SALARY_PRIORITY_ANNUAL", "125000"))
SALARY_PRIORITY_HOURLY = float(os.getenv("SALARY_PRIORITY_HOURLY", "70"))

MAX_JOBS = int(os.getenv("MAX_JOBS_PER_EMAIL", "20"))

DB_PATH = os.getenv("DB_PATH", "job_matcher.sqlite3")

DRY_RUN = os.getenv("DRY_RUN", "false").lower() == "true"



CATEGORY_NAMES = {

    "linkedin": "LinkedIn job alert",

    "recruiter": "Recruiter email",

    "jobright": "Jobright alert",

    "indeed": "Indeed alert",

    "adzuna": "Adzuna alert",

    "other": "Other"

}



def load_profile() -> dict:
    # Resume extraction runs only when resume.pdf changes or generated artifacts are missing.
    resume_path = Path(os.getenv("RESUME_PATH", "resume.pdf"))
    if resume_path.is_file() and os.getenv("RESUME_AUTO_SYNC", "true").strip().lower() in {"1", "true", "yes", "on"}:
        from resume_setup import sync_resume
        sync_resume(force=False)

    path = os.getenv("PROFILE_PATH", "profile.json")
    with open(path, "r", encoding="utf-8") as f:
        profile = json.load(f)

    # Target roles are user-owned configuration and are deliberately kept outside
    # the resume-derived profile so resume refreshes cannot overwrite preferences.
    roles_path = Path(os.getenv("TARGET_ROLES_PATH", "target_roles.json"))
    if roles_path.is_file():
        with roles_path.open("r", encoding="utf-8") as f:
            role_config = json.load(f)
        if not isinstance(role_config, dict):
            raise ValueError("target_roles.json must contain a JSON object")
        profile["target_roles"] = _as_text_list(role_config.get("target_roles", role_config.get("desired_roles", [])))
        profile["target_keywords"] = _as_text_list(role_config.get("keywords", []))
        profile["excluded_titles"] = _as_text_list(role_config.get("excluded_titles", []))
        profile["excluded_keywords"] = _as_text_list(role_config.get("excluded_keywords", []))
        profile["location_preferences"] = role_config.get("location_preferences", profile.get("location_preferences", []))
        profile["work_arrangement_preferences"] = role_config.get("work_arrangement_preferences", profile.get("work_arrangement_preferences", []))

    # Reload dynamic skill families after resume synchronization.
    global SKILL_ALIASES
    aliases_path = Path(os.getenv("SKILL_ALIASES_PATH", "skill_aliases.json"))
    if aliases_path.is_file():
        with aliases_path.open("r", encoding="utf-8") as f:
            raw_aliases = json.load(f)
        if not isinstance(raw_aliases, dict):
            raise ValueError("skill_aliases.json must contain a JSON object")
        SKILL_ALIASES = {
            str(family): tuple(str(term).lower() for term in terms if str(term).strip())
            for family, terms in raw_aliases.items() if isinstance(terms, list)
        }
    else:
        SKILL_ALIASES = {}
        log.warning("skill_aliases.json not found; capability-family alias matching is disabled")

    # Keep the user's existing profile.json intact. The optional knowledge base
    # adds structured project evidence and education/certification facts.
    kb_path = os.getenv(
        "EXPERIENCE_KB_PATH",
        str(Path(path).with_name("experience_knowledge_base.json")),
    )
    if os.path.isfile(kb_path):
        with open(kb_path, "r", encoding="utf-8") as f:
            knowledge_base = json.load(f)
        if not isinstance(knowledge_base, dict):
            raise ValueError("experience_knowledge_base.json must contain a JSON object")
        existing_projects = profile.get("projects", [])
        if not isinstance(existing_projects, list):
            existing_projects = [existing_projects]
        kb_projects = knowledge_base.get("projects", [])
        if isinstance(kb_projects, list):
            existing_ids = {
                str(item.get("id")) for item in existing_projects
                if isinstance(item, dict) and item.get("id")
            }
            existing_projects.extend(
                item for item in kb_projects
                if not isinstance(item, dict) or str(item.get("id")) not in existing_ids
            )
        profile["projects"] = existing_projects
        for key in ("education", "certifications"):
            if not profile.get(key) and knowledge_base.get(key):
                profile[key] = knowledge_base[key]
        log.info(
            "Loaded experience knowledge base: %s project(s), education=%s, certifications=%s",
            len(kb_projects) if isinstance(kb_projects, list) else 0,
            bool(profile.get("education")), bool(profile.get("certifications")),
        )
    else:
        log.info("No separate experience knowledge base found at %s; using profile.json only", kb_path)
    return profile



def db() -> sqlite3.Connection:

    conn = sqlite3.connect(DB_PATH)

    conn.execute("""CREATE TABLE IF NOT EXISTS processed_messages

        (message_id TEXT PRIMARY KEY, category TEXT, processed_at TEXT DEFAULT CURRENT_TIMESTAMP)""")

    conn.execute("""CREATE TABLE IF NOT EXISTS reported_jobs

        (job_key TEXT PRIMARY KEY, title TEXT, company TEXT, reported_at TEXT DEFAULT CURRENT_TIMESTAMP)""")

    conn.execute("""CREATE TABLE IF NOT EXISTS semantic_cache
        (cache_key TEXT PRIMARY KEY, assessment_json TEXT NOT NULL,
         created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")

    conn.commit()

    return conn



def gmail_service():

    creds = None

    token_file = os.getenv("GMAIL_TOKEN_FILE", "token.json")

    credentials_file = os.getenv("GMAIL_CREDENTIALS_FILE", "credentials.json")

    if os.path.exists(token_file):

        creds = Credentials.from_authorized_user_file(token_file, SCOPES)

    if not creds or not creds.valid:

        if creds and creds.expired and creds.refresh_token:

            try:

                creds.refresh(Request())

            except Exception as e:

                log.exception("Gmail token refresh failed: %s", e)



                raise RuntimeError(

                    "Gmail authentication failed. "

                    "Delete or rename token.json and authenticate again."

        ) from e

        else:

            if not os.path.exists(credentials_file):

                raise FileNotFoundError(

                    f"Missing {credentials_file}. Download OAuth Desktop App credentials from Google Cloud Console."

                )

            flow = InstalledAppFlow.from_client_secrets_file(credentials_file, SCOPES)

            creds = flow.run_local_server(port=0)

        with open(token_file, "w", encoding="utf-8") as f:

            f.write(creds.to_json())

    return build("gmail", "v1", credentials=creds, cache_discovery=False)

                        
                
                     
                           
         
                                                                


def _strata_direct_chat(prompt: str, system: str = "", json_mode: bool = False) -> str:
    """Call Strata Desktop through its OpenAI-compatible Chat Completions API."""
    if not STRATA_BASE_URL:
        raise RuntimeError("STRATA_BASE_URL is empty. Configure the Strata /v1 endpoint in .env.")
    if not STRATA_API_KEY:
        raise RuntimeError("STRATA_API_KEY is missing. Add the local API key from Strata Desktop settings to .env.")
    if not STRATA_MODEL:
        raise RuntimeError("STRATA_MODEL is missing. Set it to the model ID shown by Strata Desktop.")

                
    messages = ([{"role": "system", "content": system}] if system else [])
                         
     
    messages.append({"role": "user", "content": prompt})

    payload: dict[str, Any] = {
        "model": STRATA_MODEL,
        "messages": messages,
        "stream": False,
                           
    }

    if json_mode:
        payload["response_format"] = {"type": "json_object"}

               
                                                    
                                           
     

    try:
        response = requests.post(
            f"{STRATA_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {STRATA_API_KEY}", "Content-Type": "application/json"},
            json=payload,
            timeout=STRATA_TIMEOUT_SECONDS,
        )

        response.raise_for_status()

        data = response.json()
        result = data["choices"][0]["message"]["content"]
        if not isinstance(result, str) or not result.strip():
            raise ValueError("Strata returned an empty or non-text message.")
        return result
    except requests.HTTPError as e:
        status = e.response.status_code if e.response is not None else "unknown"
        body = e.response.text[:1000] if e.response is not None else str(e)
        if status == 401:
            hint = " Verify STRATA_API_KEY matches the key configured in Strata Desktop; do not use an Open WebUI key."
        else:
            hint = ""
        raise RuntimeError(f"Strata API request failed ({status}) at {STRATA_BASE_URL}: {body}.{hint}") from e
    except (requests.RequestException, ValueError, KeyError, IndexError) as e:
        raise RuntimeError(f"Strata API request failed at {STRATA_BASE_URL}: {e}") from e

                                              
                                                                  

def _ollama_direct_chat(prompt: str, system: str = "", json_mode: bool = False) -> str:
    """Call Ollama's native /api/chat endpoint (used when Strata is not configured)."""
    messages = ([{"role": "system", "content": system}] if system else [])
    messages.append({"role": "user", "content": prompt})
    payload: dict[str, Any] = {
        "model": CHAT_MODEL,
        "messages": messages,
        "stream": True,
        "options": {"num_ctx": OLLAMA_NUM_CTX},
    }
    if json_mode:
        payload["format"] = "json"

    try:
        response = requests.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload, stream=True, timeout=TIMEOUT)
        response.raise_for_status()
        chunks: list[str] = []
        for line in response.iter_lines(decode_unicode=True):
            if not line:
                continue
            if isinstance(line, bytes):
                line = line.decode("utf-8", errors="replace")
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            content = (event.get("message") or {}).get("content")
            if isinstance(content, str) and content:
                chunks.append(content)
            if event.get("error"):
                raise RuntimeError(f"Ollama returned an error: {event['error']}")
            if event.get("done"):
                break
        result = "".join(chunks)
        if not result.strip():
            raise ValueError("Ollama returned an empty response.")
        return result
    except requests.RequestException as e:
        detail = f" HTTP {e.response.status_code}: {e.response.text[:1000]}" if getattr(e, "response", None) is not None else ""
        raise RuntimeError(f"Direct Ollama request failed at {OLLAMA_BASE_URL}. Check Ollama and model '{CHAT_MODEL}'.{detail}") from e
                      
                                                   
                                           
             

                           
                                            
                                                          
                



def ollama_chat(
    prompt: str,
    system: str = "",
    json_mode: bool = False,
    chat_title: str = "Gmail Job Bot | LLM Request",
) -> str:
    """Use direct Ollama or Open WebUI according to OLLAMA_BASE_ON."""
    if OLLAMA_BASE_ON:
        if STRATA_BASE_URL:
            log.info("LLM connection mode: Strata Desktop OpenAI-compatible API (%s)", STRATA_BASE_URL)
            return _strata_direct_chat(prompt, system=system, json_mode=json_mode)
        log.info("LLM connection mode: direct Ollama (%s)", OLLAMA_BASE_URL)
        return _ollama_direct_chat(prompt, system=system, json_mode=json_mode)

    log.info("LLM connection mode: Open WebUI debugging (%s)", OPEN_WEBUI_URL)
    if not OPEN_WEBUI_API_KEY:
        raise RuntimeError(
            "OPEN_WEBUI_API_KEY is not configured. Create an API key in Open WebUI "
            "and add it to your .env file. The bot is configured to use Open WebUI, "
            "not call Ollama directly."
        )

    headers = {
        "Authorization": f"Bearer {OPEN_WEBUI_API_KEY}",
        "Content-Type": "application/json",
    }
    messages = ([{"role": "system", "content": system}] if system else [])
    messages.append({"role": "user", "content": prompt})

    # The saved chat displays both prompt layers for debugging. The actual model
    # request still sends system and user messages as separate roles.
    visible_prompt = (
        f"[SYSTEM PROMPT]\n{system}\n\n[USER PROMPT]\n{prompt}"
        if system else prompt
    )

    # Open WebUI requires caller-generated message IDs for a saved chat.
    user_id = str(uuid.uuid4())
    assistant_id = str(uuid.uuid4())
    timestamp = int(time.time())
    user_message = {
        "id": user_id,
        "role": "user",
        "content": visible_prompt,
        "timestamp": timestamp,
        "models": [CHAT_MODEL],
        "childrenIds": [assistant_id],
    }
    assistant_placeholder = {
        "id": assistant_id,
        "role": "assistant",
        "content": "",
        "parentId": user_id,
        "childrenIds": [],
        "model": CHAT_MODEL,
        "modelName": CHAT_MODEL,
        "modelIdx": 0,
        "done": False,
        "timestamp": timestamp + 1,
    }
    chat_payload = {
        "chat": {
            "title": chat_title[:120],
            "models": [CHAT_MODEL],
            "messages": [user_message, assistant_placeholder],
            "history": {
                "currentId": assistant_id,
                "messages": {
                    user_id: user_message,
                    assistant_id: assistant_placeholder,
                },
            },
        }
    }

    try:
        created = requests.post(
            f"{OPEN_WEBUI_URL}/api/v1/chats/new",
            headers=headers,
            json=chat_payload,
            timeout=30,
        )
        created.raise_for_status()
        chat_data = created.json()
        chat_id = chat_data.get("id") or chat_data.get("chat", {}).get("id")
        if not chat_id:
            raise RuntimeError(f"Open WebUI created-chat response has no chat ID: {chat_data}")

        completion_payload = {
            "chat_id": chat_id,
            "id": assistant_id,
            "user_message": {
                **user_message,
                "parentId": None,
            },
            "messages": messages,
            "model": CHAT_MODEL,
            "stream": True,
            "background_tasks": {
                "title_generation": False,
                "tags_generation": False,
                "follow_up_generation": False,
            },
        }
        if json_mode:
            completion_payload["response_format"] = {"type": "json_object"}

        response = requests.post(
            f"{OPEN_WEBUI_URL}/api/chat/completions",
            headers=headers,
            json=completion_payload,
            stream=True,
            timeout=TIMEOUT,
        )
        response.raise_for_status()

        chunks = []
        for line in response.iter_lines(decode_unicode=True):
            if not line:
                continue
            if isinstance(line, bytes):
                line = line.decode("utf-8", errors="replace")
            line = line.strip()
            if not line.startswith("data:"):
                continue
            data_text = line[5:].strip()
            if data_text == "[DONE]":
                break
            try:
                event = json.loads(data_text)
            except json.JSONDecodeError:
                continue
            choices = event.get("choices") or []
            if choices:
                choice = choices[0]
                delta = choice.get("delta") or {}
                content = delta.get("content")
                if content is None:
                    content = (choice.get("message") or {}).get("content")
                if isinstance(content, str) and content:
                    chunks.append(content)

        content = "".join(chunks)
        if not content.strip():
            # The saved chat is the source of truth if the stream format changes.
            saved = requests.get(
                f"{OPEN_WEBUI_URL}/api/v1/chats/{chat_id}",
                headers=headers,
                timeout=30,
            )
            saved.raise_for_status()
            saved_data = saved.json()
            chat = saved_data.get("chat", saved_data)
            history = chat.get("history", {})
            saved_messages = history.get("messages", {})
            assistant_message = saved_messages.get(assistant_id, {})
            content = assistant_message.get("content", "")

        if not content or not content.strip():
            raise ValueError(
                f"Open WebUI returned an empty response. Saved chat ID: {chat_id}"
            )

        log.info(
            "Open WebUI chat saved: title=%r chat_id=%s model=%s",
            chat_title[:100], chat_id, CHAT_MODEL,
        )
        return content

    except requests.RequestException as e:
        detail = ""
        if getattr(e, "response", None) is not None:
            detail = f" HTTP {e.response.status_code}: {e.response.text[:1000]}"
        raise RuntimeError(
            f"Open WebUI request failed at {OPEN_WEBUI_URL}. "
            "Check OPEN_WEBUI_URL, API key permissions, model ID, and network access."
            f"{detail}"
        ) from e


def ollama_json(
    prompt: str,
    system: str = "",
    chat_title: str = "Gmail Job Bot | LLM Request",
) -> dict:

    last_error = None



    for attempt in range(3):

        try:

            raw = ollama_chat(
                prompt,
                system + "\nReturn ONLY valid JSON. No markdown or explanations.",
                json_mode=True,
                chat_title=chat_title,
            )



            if not raw or not raw.strip():

                raise ValueError("Ollama returned an empty response")



            raw = raw.strip()



            # Remove Markdown code fences if present

            if raw.startswith("```"):

                raw = re.sub(r"^```(?:json)?\s*", "", raw)

                raw = re.sub(r"\s*```$", "", raw)



            # Extract JSON object if surrounded by extra text

            start = raw.find("{")

            end = raw.rfind("}")



            if start == -1 or end == -1:

                raise ValueError(f"No JSON object found: {raw[:500]}")



            return json.loads(raw[start:end + 1])



        except (ValueError, json.JSONDecodeError) as exc:

            last_error = exc

            log.warning(

                "Invalid Ollama JSON response (attempt %d/3): %s",

                attempt + 1, exc

            )

            time.sleep(2)



    raise ValueError(

        f"Ollama failed to return valid JSON after 3 attempts: {last_error}"

    )



def b64decode(data: str) -> str:

    try:

        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")

    except Exception:

        return ""



def extract_body(payload: dict) -> str:
    """Extract readable email text while preserving HTML anchor destinations.

    Gmail often supplies both text/plain and text/html alternatives. Returning only
    text/plain loses LinkedIn job URLs that exist solely in HTML href attributes.
    Keep the plain text as the primary body, then append the HTML link targets so
    extract_urls() can discover and fetch the actual job pages.
    """
    chunks = []

    def walk(part):
        mime = part.get("mimeType", "")
        data = (part.get("body", {}) or {}).get("data")
        if data and mime in ("text/plain", "text/html"):
            chunks.append((mime, b64decode(data)))
        for child in part.get("parts", []) or []:
            walk(child)

    walk(payload)
    plain = [v for m, v in chunks if m == "text/plain" and v.strip()]
    htmls = [v for m, v in chunks if m == "text/html" and v.strip()]

    output = "\n".join(plain)
    if htmls:
        soup = BeautifulSoup("\n".join(htmls), "html.parser")
        visible_text = soup.get_text(" ", strip=True)
        hrefs = []
        for anchor in soup.find_all("a", href=True):
            href = html.unescape(str(anchor.get("href", "")).strip())
            if href.startswith(("http://", "https://")):
                label = anchor.get_text(" ", strip=True)
                hrefs.append(f"{label} {href}".strip())
        # Include visible HTML text when no plain-text alternative exists.
        if not output:
            output = visible_text
        if hrefs:
            output += "\n\nEmail link destinations:\n" + "\n".join(dict.fromkeys(hrefs))
    return output



def headers_map(payload: dict) -> dict:

    return {h["name"].lower(): h["value"] for h in payload.get("headers", [])}



def get_message(service, message_id: str) -> dict:

    return service.users().messages().get(userId="me", id=message_id, format="full").execute()



def list_inbox(service, rescan: bool = False) -> list[dict]:

    found, token = [], None

    # --rescan deliberately ignores the Gmail checked-label while retaining

    # SQLite job deduplication, so previously reported postings are not resent.

    query = "in:inbox" if rescan else f"in:inbox -label:{GMAIL_LABEL}"

    while True:

        resp = service.users().messages().list(

            userId="me", q=query, maxResults=500, pageToken=token

        ).execute()

        found.extend(resp.get("messages", []))

        token = resp.get("nextPageToken")

        if not token:

            break

    return found



def ensure_named_label(service, label_name: str) -> str:
    """Return a Gmail label ID, creating the label when it does not exist."""
    labels = service.users().labels().list(userId="me").execute().get("labels", [])
    for label in labels:
        if label["name"].casefold() == label_name.casefold():
            return label["id"]

    created = service.users().labels().create(userId="me", body={
        "name": label_name,
        "labelListVisibility": "labelShow",
        "messageListVisibility": "show",
    }).execute()
    return created["id"]


def ensure_label(service) -> str:
    return ensure_named_label(service, GMAIL_LABEL)


def ensure_ignored_label(service) -> str:
    return ensure_named_label(service, IGNORED_LABEL)


def is_allowed_sender(sender_header: str) -> bool:
    """Allow the three exact job-alert addresses and any Dice user.dice.com address."""
    address = (parseaddr(sender_header)[1] or sender_header or "").strip().lower()
    return (
        address in ALLOWED_SENDER_ADDRESSES
        or DICE_SENDER_DOMAIN_FRAGMENT in address
    )


def move_to_ignored(service, message_id: str, ignored_label_id: str) -> None:
    """Apply Ignored and remove the message from Inbox in one Gmail API call."""
    service.users().messages().modify(
        userId="me",
        id=message_id,
        body={"addLabelIds": [ignored_label_id], "removeLabelIds": ["INBOX"]},
    ).execute()



def mark_checked(service, message_id: str, label_id: str):

    service.users().messages().modify(userId="me", id=message_id,

        body={"addLabelIds": [label_id]}).execute()



def archive_message(service, message_id: str):

    service.users().messages().modify(userId="me", id=message_id,

        body={"removeLabelIds": ["INBOX"]}).execute()



def classify_email(sender: str, subject: str, body: str) -> str:

    hay = f"{sender} {subject} {body[:3000]}".lower()

    if "jobright" in hay:

        return "jobright"

    # Adzuna alerts commonly arrive from no-reply@adzuna.ca.
    if "adzuna" in sender.lower() or "adzuna.ca" in hay:

        return "adzuna"

    if "indeed" in hay or "jobalert" in hay and "indeed" in hay:

        return "indeed"

    if "linkedin" in hay or "jobalert" in hay and "linkedin" in hay:

        return "linkedin"

    prompt = f"""Classify this email into exactly one category:

linkedin, recruiter, jobright, indeed, adzuna, other.

A recruiter category is a direct message from a person or recruiting agency about a role,

not a bulk job-board alert. Return JSON only: {{"category":"...","reason":"..."}}

From: {sender}

Subject: {subject}

Body excerpt: {body[:4500]}"""

    try:

        result = ollama_json(
            prompt,
            "You classify email. Return valid JSON only.",
            chat_title=f"Job Bot | Classification | {subject[:65]}",
        )

        category = result.get("category", "other").lower()

        return category if category in CATEGORY_NAMES else "other"

    except Exception as e:

        log.warning("Email classification failed; using other: %s", e)

        return "other"



def safe_public_url(url: str) -> bool:

    """Reject non-http(s), local/private IPs, and hostnames resolving to non-public addresses."""

    try:

        p = urlparse(url)

        if p.scheme not in ("http", "https") or not p.hostname:

            return False

        if p.username or p.password:

            return False

        host = p.hostname

        if host.lower() in {"localhost", "localhost.localdomain"}:

            return False

        try:

            addresses = {ip_address(host)}

        except ValueError:

            addresses = {ip_address(x[4][0]) for x in socket.getaddrinfo(host, None)}

        return bool(addresses) and all(a.is_global for a in addresses)

    except Exception:

        return False



def fetch_job_page(url: str) -> str:
    """Fetch a public job page safely; tolerate blocked/non-HTML responses."""
    if not safe_public_url(url):
        log.debug("Skipping unsafe job URL: %s", url)
        return ""

    try:
        response = requests.get(
            url,
            timeout=20,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
            allow_redirects=True,
        )
        final_url = response.url
        if not safe_public_url(final_url):
            log.warning("Job URL redirected to an unsafe destination; skipped: %s", url)
            return ""
        if response.status_code >= 400:
            log.info("Job page returned HTTP %s: %s", response.status_code, final_url)
            return ""

        content_type = response.headers.get("Content-Type", "").lower()
        if "html" not in content_type and "xhtml" not in content_type:
            log.info("Skipping non-HTML job response (%s): %s", content_type or "unknown content type", final_url)
            return ""

        # LinkedIn pages are frequently dynamic or access-controlled. Avoid passing
        # their responses through trafilatura, which can emit parser-tree errors.
        host = (urlparse(final_url).hostname or "").lower()
        if host.endswith("linkedin.com"):
            soup = BeautifulSoup(response.text, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
                tag.decompose()
            text = soup.get_text(" ", strip=True)
            if not text:
                log.info("LinkedIn returned no readable page text; relying on email digest: %s", final_url)
            return text[:18000]

        try:
            extracted = trafilatura.extract(
                response.text, include_comments=False, include_tables=True
            )
        except Exception as exc:
            log.info("Trafilatura could not parse %s: %s; using HTML text fallback", final_url, exc)
            extracted = None

        if extracted:
            return extracted[:18000]

        soup = BeautifulSoup(response.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
            tag.decompose()
        return soup.get_text(" ", strip=True)[:18000]

    except requests.RequestException as exc:
        log.info("Could not fetch job URL %s: %s", url, exc)
        return ""
    except Exception:
        log.exception("Unexpected error while parsing job URL %s", url)
        return ""


def extract_urls(text: str, category: str = "") -> list[str]:
    """Extract useful job URLs, excluding alert tracking/navigation and asset URLs.

    Indeed frequently blocks automated requests to its email redirect URLs (HTTP 403).
    Its alert digest already contains the job details, so Indeed messages are parsed
    directly from the email body instead of making requests to those redirects.
    """
    if category.lower() in {"indeed", "adzuna"}:
        log.info(
            "%s digest mode: skipping external URL fetches; extracting job details from email body",
            category.title(),
        )
        return []

    raw_urls = re.findall(r'https?://[^\s<>"\']+', text or "", flags=re.I)
    candidates: list[str] = []

    def add_candidate(value: str) -> None:
        value = html.unescape(value.strip().rstrip(").,;]>\"'"))
        if not value:
            return
        # LinkedIn alert emails sometimes wrap the real URL in a safety/tracking URL.
        parsed = urlparse(value)
        if parsed.hostname and parsed.hostname.lower().endswith("linkedin.com"):
            query = parse_qs(parsed.query)
            for key in ("url", "redirect", "target"):
                for nested in query.get(key, []):
                    decoded = unquote(nested)
                    if re.search(r"/(?:comm/)?jobs/view/\d+", decoded, re.I):
                        add_candidate(decoded)
            match = re.search(r"/(?:comm/)?jobs/view/(\d+)", parsed.path, re.I)
            if match:
                candidates.append(f"https://www.linkedin.com/jobs/view/{match.group(1)}/")
            return
        if category.lower() == "linkedin":
            return
        # Email digests contain decorative images and logos; they are not job pages.
        path_lower = parsed.path.lower()
        if re.search(r"\.(?:png|jpe?g|gif|webp|svg|ico|css|js)(?:$|\?)", path_lower):
            return
        if safe_public_url(value):
            candidates.append(value)

    for item in raw_urls:
        add_candidate(item)

    # Stable de-duplication while retaining the first occurrence.
    unique = list(dict.fromkeys(candidates))
    if category.lower() == "linkedin":
        log.info("LinkedIn URL filtering: found %d job-detail URL(s) in email", len(unique))
    else:
        log.info("URL extraction: found %d candidate URL(s)", len(unique))
    return unique[:15]

def extract_jobs(category: str, sender: str, subject: str, body: str, profile: dict) -> list[dict] | None:

    urls = extract_urls(body, category)
    log.info(
        "Job extraction starting: category=%s, email_body_chars=%d, job_urls=%d",
        category, len(body), len(urls),
    )

    page_context = []
    selected_urls = urls[:8]
    fetch_started = time.perf_counter()
    # Network-bound page fetches can safely overlap. Keep result order stable so
    # extraction prompts remain deterministic; the LLM itself stays serial.
    if selected_urls:
        with ThreadPoolExecutor(max_workers=min(JOB_PAGE_FETCH_WORKERS, len(selected_urls))) as pool:
            pages = list(pool.map(fetch_job_page, selected_urls))
        for url, page in zip(selected_urls, pages):
            if page:
                page_context.append({"url": url, "text": page[:9000]})
                log.info("Fetched readable job-page text: %s (%d characters)", url, len(page))
            else:
                log.info("No readable page content; relying on email digest: %s", url)
    log.info("JOB PAGE FETCH: %d URL(s), %.1f seconds, workers=%d",
             len(selected_urls), time.perf_counter() - fetch_started, JOB_PAGE_FETCH_WORKERS)

    source_guidance = ""
    if category.lower() == "adzuna":
        source_guidance = (
            "\nAdzuna alert instructions: Each listing in the email digest is a separate "
            "job opportunity. Extract every listed job, including its title, employer, "
            "location, salary and any visible job URL. The email may link to an Adzuna "
            "search result containing a topdoc_id; preserve that listing URL as the "
            "application_url/source_url when no more direct application URL is shown. "
            "Ignore Edit job alert, unsubscribe, tracking, app-store and generic links. "
            "Do not merge multiple listings into one job.\n"
        )

    prompt = f"""Extract actual job opportunities from this email and its linked page text.

Do not invent facts. Ignore tracking/unsubscribe links and generic homepages. Extract salary exactly as stated, including currency and pay period. Extract explicit minimum education/degree/certification requirements into education_requirements separately from general requirements. Do not infer a degree requirement if none is stated. Extract the original job posting creation/publication date (not the date the email was received); use ISO YYYY-MM-DD when possible. Leave fields empty/null when unavailable.

Return JSON only in this schema:

{{"jobs":[{{"title":"","company":"","location":"","employment_type":"","work_arrangement":"remote|hybrid|onsite|unknown",

"summary":"","description":"","requirements":[],"preferred_skills":[],"education_requirements":[],

"salary":"","salary_min":null,"salary_max":null,"salary_currency":"","salary_period":"",

"posted_date":"", "application_url":"","recruiter_email":"","source_url":""}}]}}

If no job is present, return {{"jobs":[]}}.

Email category: {category}
{source_guidance}
From: {sender}

Subject: {subject}

Email body:

{body[:10000]}

Linked page content:

{json.dumps(page_context, ensure_ascii=False)[:30000]}

Maximum {MAX_JOBS} jobs."""

    try:

        result = ollama_json(
            prompt,
            "You extract job postings accurately. Never fabricate missing fields.",
            chat_title=f"Job Bot | Extraction | {category.title()} | {subject[:55]}",
        )

        jobs = result.get("jobs", [])
        if not isinstance(jobs, list):
            raise ValueError("Ollama JSON field 'jobs' was not a list")
        log.info("Ollama extracted %d job candidate(s) from %s", len(jobs), subject[:100])

        normalized = []

        for j in jobs[:MAX_JOBS]:

            if not isinstance(j, dict) or not (j.get("title") or "").strip():

                continue

            if not j.get("work_arrangement") or str(j.get("work_arrangement")).lower() not in {"remote", "hybrid", "onsite", "on-site", "unknown"}:

                arrangement_text = " ".join(str(j.get(k, "")) for k in ("location", "employment_type", "summary", "description")).lower()

                if any(term in arrangement_text for term in ("hybrid", "partially remote", "partly remote")):

                    j["work_arrangement"] = "hybrid"

                elif any(term in arrangement_text for term in ("remote", "work from home", "distributed", "anywhere")):

                    j["work_arrangement"] = "remote"

                elif any(term in arrangement_text for term in ("onsite", "on-site", "on site", "in office", "in-office")):

                    j["work_arrangement"] = "onsite"

                else:

                    j["work_arrangement"] = "unknown"

            else:

                j["work_arrangement"] = str(j["work_arrangement"]).lower().replace("on-site", "onsite")

            if not isinstance(j.get("education_requirements"), list):
                j["education_requirements"] = _as_text_list(j.get("education_requirements", []))

            if not j.get("application_url"):

                j["application_url"] = j.get("source_url", "")

            if not j.get("recruiter_email"):

                _, email = parseaddr(sender)

                if email and "@" in email and category == "recruiter":

                    j["recruiter_email"] = email

            normalized.append(j)

        return normalized

    except Exception as e:

        log.exception("Job extraction failed: %s", e)

        return None



def cosine_text_similarity(a: str, b: str) -> float:

    if not a.strip() or not b.strip():

        return 0.0

    try:

        matrix = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), max_features=12000).fit_transform([a, b])

        return float(cosine_similarity(matrix[0:1], matrix[1:2])[0][0])

    except ValueError:

        return 0.0



def _as_text_list(value: Any) -> list[str]:
    """Normalize profile/job fields that may be strings, lists, or dictionaries."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, dict):
        parts = []
        for item in value.values():
            parts.extend(_as_text_list(item))
        return parts
    if isinstance(value, (list, tuple, set)):
        parts = []
        for item in value:
            if isinstance(item, dict):
                for key in ("name", "skill", "title", "highlights", "description", "summary", "text"):
                    if item.get(key):
                        parts.extend(_as_text_list(item[key]))
            else:
                parts.extend(_as_text_list(item))
        return parts
    return [str(value)]


# Skill capability families are generated from resume.pdf and stored separately.
# They are loaded in load_profile() after any required resume synchronization.
SKILL_ALIASES: dict[str, tuple[str, ...]] = {}


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    padded = f" {re.sub(r'[^a-z0-9+#.-]+', ' ', text.lower())} "
    return any(f" {re.sub(r'[^a-z0-9+#.-]+', ' ', term.lower()).strip()} " in padded for term in terms)


def _requirement_supported(requirement: str, evidence: str) -> bool:
    """Check requirement against the whole CV evidence, not isolated skill labels."""
    req = requirement.lower().strip()
    ev = evidence.lower()
    if not req or not ev:
        return False

    # Capability-level aliases bridge wording such as "enterprise applications"
    # and the concrete platforms/tools documented in a candidate's CV.
    for aliases in SKILL_ALIASES.values():
        if _contains_any(req, aliases) and _contains_any(ev, aliases):
            return True

    # Exact phrases and fuzzy phrase matches handle small wording differences.
    if req in ev or fuzz.partial_ratio(req, ev) >= 91:
        return True

    # For longer requirements, compare meaningful tokens across the entire CV.
    stop = {"experience", "knowledge", "understanding", "ability", "strong", "excellent",
            "working", "work", "with", "and", "the", "for", "from", "into", "using",
            "including", "such", "as", "years", "required", "preferred", "proven",
            "demonstrated", "skills", "skill", "plus", "related"}
    tokens = {t for t in re.findall(r"[a-z][a-z0-9+#.-]{2,}", req) if t not in stop}
    if len(tokens) >= 2:
        matched = sum(1 for token in tokens if token in ev)
        if matched / len(tokens) >= 0.65:
            return True
        # Partial token-set similarity is useful for equivalent phrasing, but
        # requires a substantial overlap to avoid matching generic wording.
        if fuzz.token_set_ratio(req, ev) >= 82:
            return True
    return False


def _education_level(text: str) -> int:
    """Coarse education level: high school=1 through doctorate=5."""
    value = str(text or "").lower()
    if any(term in value for term in ("ph.d", "phd", "doctorate", "doctoral")):
        return 5
    if any(term in value for term in ("master", "mba", "m.sc", "msc", "m.eng", "meng")):
        return 4
    if any(term in value for term in ("bachelor", "b.sc", "bsc", "b.eng", "beng", "undergraduate")):
        return 3
    if any(term in value for term in ("associate", "college diploma", "advanced diploma", "diploma")):
        return 2
    if any(term in value for term in ("high school", "secondary school", "ged")):
        return 1
    return 0


def _education_requirement_supported(requirement: str, education_evidence: str) -> bool:
    """Compare explicit education requirements with education listed in profile."""
    req = str(requirement or "").strip().lower()
    evidence = str(education_evidence or "").strip().lower()
    if not req or not evidence:
        return False
    req_level = _education_level(req)
    candidate_level = _education_level(evidence)
    if req_level and candidate_level:
        if candidate_level < req_level:
            return False
        # If a discipline is explicitly specified, look for it in the candidate's
        # education record. Related-field/equivalent language allows level match.
        disciplines = {
            "computer science": ("computer science", "computing", "software engineering", "information technology", "information systems"),
            "engineering": ("engineering", "engineer"),
            "business": ("business", "commerce", "management"),
            "accounting": ("accounting", "finance"),
        }
        for label, aliases in disciplines.items():
            if label in req and not any(alias in evidence for alias in aliases):
                if "related field" not in req and "equivalent" not in req:
                    return False
        return True
    return _requirement_supported(req, evidence)


def _salary_details(job: dict) -> tuple[float | None, str | None]:
    """Return the highest stated compensation and its normalized period."""
    period_text = " ".join(str(job.get(k) or "") for k in ("salary_period", "salary")).lower()
    period = str(job.get("salary_period") or "").lower()
    if any(x in period_text for x in ("/hour", "per hour", "hourly", " an hour", "hr")):
        basis = "hourly"
    elif any(x in period_text for x in ("/year", "per year", "annually", "annual", "per annum", "yearly", " p.a.")):
        basis = "annual"
    elif any(x in period_text for x in ("/month", "per month", "monthly")):
        basis = "monthly"
    elif any(x in period_text for x in ("/week", "per week", "weekly")):
        basis = "weekly"
    elif any(x in period_text for x in ("/day", "per day", "daily")):
        basis = "daily"
    elif any(x in period_text for x in ("/biweek", "bi-weekly", "biweekly", "every two weeks")):
        basis = "biweekly"
    else:
        basis = None

    values = []
    for key in ("salary_min", "salary_max"):
        raw = job.get(key)
        try:
            number = float(str(raw).replace(",", "").replace("$", ""))
            if number > 0:
                values.append(number)
        except (TypeError, ValueError):
            pass
    if not values:
        raw_salary = str(job.get("salary") or "")
        # Avoid interpreting a bare currency/year label as a salary amount.
        values = [float(x.replace(",", "")) for x in re.findall(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?", raw_salary)]
    if not values or basis is None:
        return None, basis
    amount = max(values)
    if basis == "monthly":
        amount *= 12
        basis = "annual"
    elif basis == "weekly":
        amount *= 52
        basis = "annual"
    elif basis == "biweekly":
        amount *= 26
        basis = "annual"
    elif basis == "daily":
        amount *= 260
        basis = "annual"
    return amount, basis


def _salary_priority(job: dict) -> bool:
    amount, basis = _salary_details(job)
    if amount is None or basis is None:
        return False
    threshold = SALARY_PRIORITY_HOURLY if basis == "hourly" else SALARY_PRIORITY_ANNUAL
    return amount >= threshold



def _semantic_profile_evidence(profile: dict) -> list[dict[str, str]]:
    """Build compact, traceable candidate evidence records for the LLM."""
    records: list[dict[str, str]] = []

    def flatten(value: Any, depth: int = 0) -> str:
        if value is None or depth > 5:
            return ""
        if isinstance(value, dict):
            parts = []
            ignored = {"id", "url", "email", "phone", "start_date", "end_date", "location"}
            for key, item in value.items():
                if str(key).lower() in ignored:
                    continue
                text = flatten(item, depth + 1)
                if text:
                    parts.append(f"{key}: {text}")
            return "; ".join(parts)
        if isinstance(value, (list, tuple, set)):
            return "; ".join(filter(None, (flatten(item, depth + 1) for item in value)))
        return str(value).strip()

    def add(prefix: str, label: str, value: Any) -> None:
        text = flatten(value)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return
        # Keep each evidence item concise; preserve the most useful beginning.
        text = text[:850]
        if any(item["text"].lower() == text.lower() for item in records):
            return
        records.append({"evidence_id": f"{prefix}{len(records)+1:02d}", "label": label[:140], "text": text})

    projects = profile.get("projects", [])
    if isinstance(projects, dict):
        projects = list(projects.values())
    if isinstance(projects, list):
        for item in projects:
            if isinstance(item, dict):
                label = str(item.get("project") or item.get("name") or item.get("client") or "Project experience")
            else:
                label = "Project experience"
            add("P", label, item)

    # Include role-level experience as additional evidence when present.
    for key in ("experience", "work_experience", "professional_experience", "career_history", "employment_history"):
        value = profile.get(key)
        items = value if isinstance(value, list) else ([value] if value else [])
        for item in items:
            if isinstance(item, dict):
                label = str(item.get("company") or item.get("employer") or item.get("title") or key)
            else:
                label = key.replace("_", " ").title()
            add("E", label, item)

    add("S", "Professional summary", profile.get("summary") or profile.get("professional_summary"))
    add("S", "Technical skills and competencies", {
        "skills": profile.get("skills", []),
        "technical_skills": profile.get("technical_skills", []),
        "core_competencies": profile.get("core_competencies", []),
    })
    add("C", "Certifications", profile.get("certifications", []))
    return records


def _rank_semantic_evidence(job: dict, records: list[dict[str, str]]) -> list[dict[str, str]]:
    """Select the most relevant evidence from the entire candidate history."""
    if len(records) <= SEMANTIC_MAX_EVIDENCE_ITEMS:
        return records
    job_text = " ".join([str(job.get(k) or "") for k in ("title", "summary", "description")] +
                        _as_text_list(job.get("requirements", [])) +
                        _as_text_list(job.get("preferred_skills", [])))
    ranked = []
    for index, item in enumerate(records):
        corpus = f"{item.get('label', '')} {item.get('text', '')}"
        score = fuzz.token_set_ratio(job_text.lower(), corpus.lower()) if job_text.strip() else 0
        # Keep early general summary/skills evidence eligible without allowing it
        # to crowd out directly relevant project records.
        if item.get("evidence_id", "").startswith(("S", "C")):
            score += 4
        ranked.append((score, -index, item))
    ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)
    selected = [row[2] for row in ranked[:SEMANTIC_MAX_EVIDENCE_ITEMS]]
    log.debug("Semantic evidence retrieval selected %d of %d records", len(selected), len(records))
    return selected


def _semantic_cache_key(job: dict, profile: dict) -> str:
    evidence = _semantic_profile_evidence(profile)
    payload = {
        "version": SEMANTIC_CACHE_VERSION,
        "model": STRATA_MODEL if STRATA_BASE_URL and STRATA_MODEL else CHAT_MODEL,
        "provider": "strata" if STRATA_BASE_URL else ("ollama" if OLLAMA_BASE_ON else "open_webui"),
        "semantic_blend": SEMANTIC_EXPERIENCE_BLEND,
        "evidence_limit": SEMANTIC_MAX_EVIDENCE_ITEMS,
        "job": {k: job.get(k) for k in ("title", "company", "summary", "description", "requirements", "preferred_skills", "education_requirements")},
        "evidence": evidence,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def evaluate_semantic_fit(job: dict, profile: dict) -> dict | None:
    """Ask the configured LLM to map job requirements to traceable CV evidence.

    Only assessments that cite evidence IDs actually supplied to the model are
    retained. Any LLM/JSON failure returns None so deterministic scoring can run.
    """
    if not SEMANTIC_MATCHING_ENABLED:
        return None

    evidence = _rank_semantic_evidence(job, _semantic_profile_evidence(profile))
    if not evidence:
        log.warning("Semantic evaluation skipped: no candidate project/experience evidence was found")
        return None

    requirements = _as_text_list(job.get("requirements", []))[:15]
    preferred = _as_text_list(job.get("preferred_skills", []))[:10]
    education = _as_text_list(job.get("education_requirements", []))[:5]
    job_material = {
        "title": str(job.get("title") or "")[:250],
        "company": str(job.get("company") or "")[:200],
        "summary": str(job.get("summary") or "")[:1800],
        "description": str(job.get("description") or "")[:SEMANTIC_MAX_JOB_CHARS],
        "required_requirements": requirements,
        "preferred_requirements": preferred,
        "education_requirements": education,
    }
    prompt = f"""Evaluate this job against the candidate's documented professional experience.

IMPORTANT RULES:
- Use ONLY the candidate evidence records supplied below. Do not invent employers, projects, responsibilities, technologies, years, credentials, or outcomes.
- For every requirement assessment, cite one or more exact evidence_id values from the supplied records. Never invent an evidence_id.
- Distinguish direct experience from transferable experience. Transferable means the evidence demonstrates a closely related capability, not merely a similar keyword.
- Mark a requirement partial when evidence is adjacent but insufficient to claim it is met.
- Mark not_evidenced when the supplied records do not support it. Absence of evidence is not proof the candidate lacks the skill.
- Do not infer education credentials. Education is scored separately by deterministic matching.
- Be conservative. A long career or broad technology list does not automatically satisfy every requirement.
- Return valid JSON only, matching this schema exactly:
{{"role_fit":0,"experience_fit":0,"requirement_assessments":[{{"requirement":"","kind":"required|preferred","assessment":"direct|transferable|partial|not_evidenced","evidence_ids":[],"reason":""}}],"relevant_projects":[{{"evidence_id":"","relevance":""}}],"strengths":[],"gaps":[],"confidence":"low|medium|high"}}

JOB:
{json.dumps(job_material, ensure_ascii=False)}

CANDIDATE EVIDENCE:
{json.dumps(evidence, ensure_ascii=False)}
"""
    try:
        result = ollama_json(
            prompt,
            "You are a conservative, evidence-based technical recruiter and career evaluator. Return only the requested JSON.",
            chat_title=f"Job Bot | Semantic Match | {str(job.get('title') or 'Job')[:60]}",
        )
        valid_ids = {item["evidence_id"] for item in evidence}
        allowed_requirements = [(r, "required") for r in requirements] + [(r, "preferred") for r in preferred]
        validated_assessments = []
        for item in result.get("requirement_assessments", []) if isinstance(result, dict) else []:
            if not isinstance(item, dict):
                continue
            candidate_req = str(item.get("requirement") or "").strip()
            if not candidate_req:
                continue
            match = max(
                allowed_requirements,
                key=lambda pair: fuzz.token_set_ratio(candidate_req.lower(), pair[0].lower()),
                default=None,
            )
            if not match or fuzz.token_set_ratio(candidate_req.lower(), match[0].lower()) < 88:
                continue
            evidence_ids = [str(x) for x in item.get("evidence_ids", []) if str(x) in valid_ids]
            assessment = str(item.get("assessment") or "not_evidenced").lower()
            if assessment not in {"direct", "transferable", "partial", "not_evidenced"}:
                assessment = "not_evidenced"
            # A positive assessment without traceable evidence is downgraded.
            if assessment in {"direct", "transferable", "partial"} and not evidence_ids:
                assessment = "not_evidenced"
            validated_assessments.append({
                "requirement": match[0],
                "kind": match[1],
                "assessment": assessment,
                "evidence_ids": evidence_ids,
                "reason": str(item.get("reason") or "")[:500],
            })

        def bounded_score(value: Any) -> float | None:
            try:
                return max(0.0, min(100.0, float(value)))
            except (TypeError, ValueError):
                return None

        evidence_by_id = {item["evidence_id"]: item for item in evidence}
        relevant_projects = []
        for item in result.get("relevant_projects", []) if isinstance(result, dict) else []:
            if isinstance(item, dict) and str(item.get("evidence_id")) in valid_ids:
                ev = evidence_by_id[str(item["evidence_id"])]
                relevant_projects.append({
                    "evidence_id": ev["evidence_id"],
                    "label": ev["label"],
                    "relevance": str(item.get("relevance") or "")[:400],
                })

        validated = {
            "role_fit": bounded_score(result.get("role_fit")),
            "experience_fit": bounded_score(result.get("experience_fit")),
            "requirement_assessments": validated_assessments,
            "relevant_projects": relevant_projects[:6],
            "strengths": [str(x)[:250] for x in result.get("strengths", [])[:6]],
            "gaps": [str(x)[:250] for x in result.get("gaps", [])[:8]],
            "confidence": str(result.get("confidence") or "low").lower(),
            "evidence_record_count": len(evidence),
        }
        if validated["confidence"] not in {"low", "medium", "high"}:
            validated["confidence"] = "low"
        log.info(
            "SEMANTIC EVALUATION: %s at %s | assessments=%d | projects=%d | role_fit=%s | experience_fit=%s | confidence=%s",
            job.get("title", ""), job.get("company", ""), len(validated_assessments),
            len(relevant_projects), validated["role_fit"], validated["experience_fit"], validated["confidence"],
        )
        return validated
    except Exception as exc:
        log.warning("Semantic evaluation failed for %s; using deterministic matching only: %s", job.get("title", ""), exc)
        return None

def score_job(job: dict, profile: dict, semantic_assessment: dict | None = None) -> dict:
    """Score job fit while distinguishing a weak match from missing job data.

    Missing requirements, preferred skills, or a missing description are excluded
    from the denominator rather than treated as candidate failures. The resulting
    score is normalized over the dimensions that were actually supplied, and a
    confidence flag warns when the source email did not contain enough detail.
    """
    profile_skills = _as_text_list(profile.get("skills", []))
    skills = list(dict.fromkeys(s.strip().lower() for s in profile_skills if s.strip()))

    evidence_keys = (
        "experience", "work_experience", "professional_experience",
        "career_history", "employment_history", "projects", "certifications",
        "technical_skills", "core_competencies", "expertise", "responsibilities",
    )
    experience_text_parts: list[str] = []

    def collect_evidence(value: Any, depth: int = 0) -> None:
        if value is None or depth > 6:
            return
        if isinstance(value, dict):
            for key, item in value.items():
                if str(key).lower() in {"id", "url", "email", "phone", "start_date", "end_date", "location"}:
                    continue
                collect_evidence(item, depth + 1)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                collect_evidence(item, depth + 1)
        elif isinstance(value, str) and value.strip():
            experience_text_parts.append(value.strip())

    for key in evidence_keys:
        if key in profile:
            collect_evidence(profile.get(key))

    profile_summary = " ".join(_as_text_list(profile.get("summary", profile.get("professional_summary", ""))))
    target_roles_list = _as_text_list(profile.get("target_roles", profile.get("desired_roles", [])))
    target_roles = " ".join(target_roles_list)
    target_keywords = " ".join(_as_text_list(profile.get("target_keywords", [])))
    profile_evidence = " ".join(profile_skills + [profile_summary] + experience_text_parts)
    profile_evidence = re.sub(r"\s+", " ", profile_evidence).strip().lower()

    job_title = str(job.get("title", "") or "")
    job_summary = " ".join(_as_text_list(job.get("summary", "")))
    job_description = " ".join(_as_text_list(job.get("description", "")))
    required = _as_text_list(job.get("requirements", []))
    preferred = _as_text_list(job.get("preferred_skills", []))
    education_requirements = _as_text_list(job.get("education_requirements", []))
    education_keys = ("education", "educational_background", "academic_background", "degrees", "qualifications")
    education_evidence = " ".join(
        part for key in education_keys for part in _as_text_list(profile.get(key, []))
    )
    job_text = " ".join([job_title, job_summary, job_description] + required + preferred).lower()

    # Match capability families, not individual synonymous labels. This avoids
    # counting MuleSoft, MuleSoft 4 and Anypoint as three independent skills.
    matched_skill_labels: list[str] = []
    matched_skill_families: set[str] = set()
    profile_skill_families: set[str] = set()
    for family, aliases in SKILL_ALIASES.items():
        if _contains_any(profile_evidence, aliases):
            profile_skill_families.add(family)
        if _contains_any(job_text, aliases) and _contains_any(profile_evidence, aliases):
            matched_skill_families.add(family)

    for skill in profile_skills:
        skill_l = skill.lower().strip()
        if skill_l and (_contains_any(job_text, (skill_l,)) or fuzz.partial_ratio(skill_l, job_text) >= 96):
            matched_skill_labels.append(skill)

    # Measure coverage against the capabilities the JOB asks for, not the
    # candidate's broad profile inventory. This prevents a broad CV from making
    # a narrow job appear like a weak match (or a tiny denominator inflating it).
    job_skill_families = {
        family for family, aliases in SKILL_ALIASES.items()
        if _contains_any(job_text, aliases)
    }
    skill_denominator = len(job_skill_families)
    skill_ratio = (
        len(matched_skill_families & job_skill_families) / skill_denominator
        if skill_denominator else 0.0
    )

    semantic_by_requirement = {
        (item.get("kind"), item.get("requirement", "").strip().lower()): item
        for item in (semantic_assessment or {}).get("requirement_assessments", [])
        if isinstance(item, dict)
    }

    def requirement_value(requirement: str, kind: str) -> tuple[float, str | None]:
        if _requirement_supported(requirement, profile_evidence):
            return 1.0, "direct"
        item = semantic_by_requirement.get((kind, requirement.strip().lower()))
        if not item:
            return 0.0, None
        classification = item.get("assessment")
        values = {"direct": 1.0, "transferable": 0.8, "partial": 0.35, "not_evidenced": 0.0}
        return values.get(classification, 0.0), classification

    required_values = {r: requirement_value(r, "required") for r in required}
    matched_requirements = [r for r, (value, _) in required_values.items() if value >= 0.8]
    missing_requirements = [r for r, (value, _) in required_values.items() if value < 0.8]
    partially_supported_requirements = [r for r, (value, classification) in required_values.items() if 0 < value < 0.8 or classification == "partial"]
    req_ratio = sum(value for value, _ in required_values.values()) / len(required) if required else 0.0

    preferred_values = {p: requirement_value(p, "preferred") for p in preferred}
    matched_preferred = [p for p, (value, _) in preferred_values.items() if value >= 0.8]
    pref_ratio = sum(value for value, _ in preferred_values.values()) / len(preferred) if preferred else 0.0

    # TF-IDF alone undervalues exact role matches when an alert contains only a
    # short title. Combine it with direct comparison against the user's target roles.
    title_role_ratio = max(
        (max(
            fuzz.token_set_ratio(role.lower(), job_title.lower()),
            fuzz.partial_ratio(role.lower(), job_title.lower()),
        ) / 100.0 for role in target_roles_list),
        default=0.0,
    )
    target_text = f"{target_roles} {target_keywords} {profile_summary}".strip()
    role_tfidf = cosine_text_similarity(target_text, f"{job_title} {job_summary}")
    role_sim = max(role_tfidf, title_role_ratio)
    semantic_role_fit = (semantic_assessment or {}).get("role_fit")
    if semantic_role_fit is not None:
        role_sim = (role_sim * (1.0 - SEMANTIC_EXPERIENCE_BLEND * 0.5)) + (semantic_role_fit / 100.0 * SEMANTIC_EXPERIENCE_BLEND * 0.5)

    exp_text = " ".join(experience_text_parts) or profile_summary
    comparison_job_text = f"{job_description} {job_summary}".strip()
    exp_tfidf = cosine_text_similarity(exp_text, comparison_job_text) if comparison_job_text else 0.0
    experience_job_families = {
        family for family, aliases in SKILL_ALIASES.items()
        if _contains_any(comparison_job_text, aliases)
    }
    experience_family_coverage = (
        len(matched_skill_families & experience_job_families) / max(1, len(experience_job_families))
        if experience_job_families else 0.0
    )
    # TF-IDF is lexical and often scores experienced candidates poorly when a
    # posting uses different wording. Blend it with documented capability-family
    # overlap, capped so a broad keyword list cannot produce a perfect score.
    exp_sim = max(exp_tfidf, min(0.70, experience_family_coverage * 0.70))
    semantic_experience_fit = (semantic_assessment or {}).get("experience_fit")
    if semantic_experience_fit is not None:
        blend = SEMANTIC_EXPERIENCE_BLEND
        exp_sim = (exp_sim * (1.0 - blend)) + ((semantic_experience_fit / 100.0) * blend)

    matched_education = [
        item for item in education_requirements
        if _education_requirement_supported(item, education_evidence)
    ]
    education_ratio = (
        len(matched_education) / len(education_requirements)
        if education_requirements and education_evidence.strip() else 0.0
    )
    salary_amount, salary_basis = _salary_details(job)
    salary_threshold = (
        SALARY_PRIORITY_HOURLY if salary_basis == "hourly" else SALARY_PRIORITY_ANNUAL
    )
    salary_ratio = min(1.0, salary_amount / salary_threshold) if salary_amount and salary_threshold else 0.0

    # Determine which dimensions have evidence. Do not award or deduct points for
    # fields the email/LLM did not provide; normalize the available dimensions.
    weights = {
        # Required skills and skill-family overlap are each increased by 25%.
        "required_skills": 40.0,
        "skill_overlap": 15.0,
        "role_alignment": 20.0,
        "experience_similarity": 15.0,
        "preferred_skills": 8.0,
        "education": 6.0,
        "salary": 6.0,
        "location": 3.0,
        "work_arrangement": 2.0,
    }
    ratios = {
        "required_skills": req_ratio,
        "skill_overlap": skill_ratio,
        "role_alignment": role_sim,
        "experience_similarity": exp_sim,
        "preferred_skills": pref_ratio,
        "education": education_ratio,
        "salary": salary_ratio,
    }
    active_weights = dict(weights)
    if not required:
        active_weights.pop("required_skills")
    if not job_skill_families:
        active_weights.pop("skill_overlap")
    if not preferred:
        active_weights.pop("preferred_skills")
    if not education_requirements or not education_evidence.strip():
        active_weights.pop("education")
    if salary_amount is None or salary_basis is None:
        active_weights.pop("salary")
    if len(comparison_job_text.strip()) < 100:
        active_weights.pop("experience_similarity")

    location_prefs = _as_text_list(profile.get("preferences", {}).get("locations", []))
    job_loc = str(job.get("location", "")).lower()
    if not job_loc or job_loc in {"unknown", "not specified", "n/a", "unspecified"}:
        location_score = None
    elif any(term in job_loc for term in ("remote", "work from home", "anywhere")):
        location_score = 0.9
    elif not location_prefs:
        location_score = 0.65
    else:
        location_aliases = {
            "vancouver metro area, british columbia, canada": ["vancouver", "greater vancouver", "burnaby", "surrey", "richmond", "langley", "coquitlam", "new westminster", "north vancouver"],
            "calgary, alberta, canada": ["calgary"],
            "edmonton, alberta, canada": ["edmonton"],
            "waterloo, ontario, canada": ["waterloo"],
            "kitchener, ontario, canada": ["kitchener"],
        }
        matches_preference = any(
            alias in job_loc
            for preference in location_prefs
            for alias in location_aliases.get(preference.lower(), [preference.lower()])
        )
        if matches_preference:
            location_score = 1.0
        elif "canada" in job_loc or any(x in job_loc for x in ("ontario", "alberta", "british columbia", "quebec")):
            location_score = 0.65
        else:
            location_score = 0.35

    arrangement = str(job.get("work_arrangement", "unknown")).lower().replace("on-site", "onsite")
    arrangement_scores = {"remote": 1.0, "hybrid": 0.85, "onsite": 0.65}
    arrangement_score = arrangement_scores.get(arrangement, 0.65)
    ratios["location"] = location_score
    ratios["work_arrangement"] = arrangement_score
    # Unknown context is not a neutral pass. Exclude it from the denominator
    # and report it as unknown so confidence remains separate from fit.
    if location_score is None:
        active_weights.pop("location")
    if arrangement_score is None:
        active_weights.pop("work_arrangement")

    available_weight = sum(active_weights.values()) or 1.0
    raw_points = {key: weights[key] * ratios[key] for key in active_weights}
    # Normalize to 100 so absent source fields do not silently drag down the score.
    breakdown = {
        key: round((value / available_weight) * 100.0, 1)
        for key, value in raw_points.items()
    }
    score = max(0, min(100, round(sum(breakdown.values()))))

    description_chars = len(job_description.strip())
    summary_chars = len(job_summary.strip())
    if description_chars >= 500 and len(required) >= 2:
        confidence = "high"
    elif description_chars >= 250 or summary_chars >= 150 or len(required) >= 2:
        confidence = "medium"
    else:
        confidence = "low"

    technical_keys = [k for k in active_weights if k not in {"location", "work_arrangement"}]
    technical_available = sum(active_weights[k] for k in technical_keys) or 1.0
    technical_points = sum(raw_points[k] for k in technical_keys)
    technical_score = round(technical_points / technical_available * 100.0, 1)

    result = {
        "score": score,
        "matched_skills": list(dict.fromkeys(matched_skill_labels))[:25],
        "matched_requirements": matched_requirements,
        "missing_requirements": missing_requirements,
        "partially_supported_requirements": partially_supported_requirements,
        "matched_education_requirements": matched_education,
        "missing_education_requirements": [e for e in education_requirements if e not in matched_education],
        "score_breakdown": breakdown,
        "match_diagnostics": {
            "confidence": confidence,
            "required_count": len(required),
            "matched_required_count": len(matched_requirements),
            "preferred_count": len(preferred),
            "matched_preferred_count": len(matched_preferred),
            "education_requirement_count": len(education_requirements),
            "matched_education_count": len(matched_education),
            "education_fit": round(education_ratio, 3) if education_requirements and education_evidence.strip() else None,
            "salary_amount_normalized": round(salary_amount, 2) if salary_amount is not None else None,
            "salary_basis": salary_basis,
            "salary_threshold": salary_threshold if salary_basis else None,
            "salary_priority": _salary_priority(job),
            "salary_fit": round(salary_ratio, 3) if salary_amount is not None else None,
            "matched_skill_family_count": len(matched_skill_families & job_skill_families),
            "job_skill_family_count": len(job_skill_families),
            "profile_skill_family_count": len(profile_skill_families),
            "location_known": location_score is not None,
            "work_arrangement_known": arrangement_score is not None,
            "role_similarity": round(role_sim, 3),
            "experience_similarity": round(exp_sim, 3),
            "experience_tfidf": round(exp_tfidf, 3),
            "experience_family_coverage": round(experience_family_coverage, 3),
            "technical_score": technical_score,
            "location_fit": round(location_score, 2),
            "work_arrangement_fit": round(arrangement_score, 2),
            "profile_evidence_chars": len(profile_evidence),
            "job_text_chars": len(job_text),
            "job_description_chars": description_chars,
            "available_weight": round(available_weight, 1),
            "semantic_matching_used": bool(semantic_assessment),
            "semantic_matching_status": "used" if semantic_assessment else ("disabled" if not SEMANTIC_MATCHING_ENABLED else "unavailable_fallback"),
            "semantic_confidence": (semantic_assessment or {}).get("confidence"),
            "semantic_experience_fit": semantic_experience_fit,
            "semantic_role_fit": semantic_role_fit,
            "semantic_assessments_count": len((semantic_assessment or {}).get("requirement_assessments", [])),
        },
        "semantic_assessment": semantic_assessment,
    }
    if not profile_evidence.strip():
        log.warning("PROFILE EVIDENCE EMPTY: scoring profile contains no recognized skills, summary, experience, projects or competency text")
    if confidence == "low":
        log.warning(
            "LOW JOB-DATA CONFIDENCE: %s at %s has only %d description chars, %d summary chars, %d requirements and %d preferred skills; score is provisional",
            job_title, job.get("company", ""), description_chars, summary_chars, len(required), len(preferred),
        )
    log.info(
        "JOB SCORE BREAKDOWN: %s at %s | total=%d | confidence=%s | technical=%.1f/100 | required=%d/%d | skill_families=%d/%d | role=%.3f | experience=%.3f (tfidf=%.3f,families=%.3f) | preferred=%d/%d | profile_chars=%d | job_chars=%d | description_chars=%d | location=%.2f | arrangement=%.2f | active_weight=%.1f | missing=%s",
        job_title, job.get("company", ""), score, confidence, technical_score,
        len(matched_requirements), len(required), len(matched_skill_families), len(profile_skill_families),
        role_sim, exp_sim, exp_tfidf, experience_family_coverage,
        len(matched_preferred), len(preferred),
        len(profile_evidence), len(job_text), description_chars,
        location_score, arrangement_score, available_weight,
        "; ".join(missing_requirements[:6]) or "none",
    )
    return result


def job_key(job: dict) -> str:

    raw = "|".join(str(job.get(k, "")).strip().lower() for k in

                   ("title", "company", "application_url", "source_url"))

    import hashlib

    return hashlib.sha256(raw.encode("utf-8")).hexdigest()



def salary_sort_value(job: dict) -> float:

    """Return an annual-equivalent numeric salary for ranking; unknown last.

                                            

                            

            

                                                        

                           

                              

                                       

                

                                                  

                                                                  

                                                         

    Hourly rates are annualized at 2,080 hours. Currency is not converted, so
    callers should treat this as a within-currency ordering signal only.
    """
    amount, basis = _salary_details(job)
    if amount is None or basis is None:
        return -1.0
    return amount * 2080 if basis == "hourly" else amount



def posted_sort_value(job: dict) -> float:

    """Parse common ISO/date values; unknown dates sort last."""

    raw = str(job.get("posted_date", "") or "").strip()

    if not raw:

        return float("-inf")

    try:

        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))

        if value.tzinfo is None:

            value = value.replace(tzinfo=timezone.utc)

        return value.timestamp()

    except ValueError:

        for fmt in ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y"):

            try:

                return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc).timestamp()

            except ValueError:

                pass

    return float("-inf")



def sort_report_jobs(jobs: list[dict]) -> list[dict]:

    # First prioritize roles meeting the stated compensation target; within each
    # group, rank by match score, disclosed salary, then posting date.
    return sorted(jobs, key=lambda j: (
        bool(j.get("match", {}).get("match_diagnostics", {}).get("salary_priority", _salary_priority(j))),
        int(j.get("match", {}).get("score", 0)),
        salary_sort_value(j),
        posted_sort_value(j),
    ), reverse=True)



def build_html_report(jobs: list[dict], source_category: str) -> str:

    jobs = sort_report_jobs(jobs)

    cards = []

    for j in jobs:

        score = j["match"]["score"]

        score_color = "#16803c" if score >= 80 else "#b7791f" if score >= 65 else "#64748b"

        title = html.escape(j.get("title") or "Job title not provided")

        company = html.escape(j.get("company") or "Company not identified")

        summary = html.escape(j.get("summary") or (j.get("description", "")[:500]) or "No summary was available.")

        location = html.escape(j.get("location") or "Location not specified")

        arrangement = html.escape(str(j.get("work_arrangement") or "unknown").title())

        salary = html.escape(str(j.get("salary") or "Not disclosed"))

        if salary == "Not disclosed" and (j.get("salary_min") or j.get("salary_max")):

            low, high = j.get("salary_min"), j.get("salary_max")

            currency = html.escape(str(j.get("salary_currency") or ""))

            period = html.escape(str(j.get("salary_period") or ""))

            try:

                low_num = float(str(low).replace(",", "")) if low not in (None, "") else None

                high_num = float(str(high).replace(",", "")) if high not in (None, "") else None

                if low_num is not None and high_num is not None:

                    salary = f"{currency} {low_num:,.0f}–{high_num:,.0f} {period}".strip()

                else:

                    salary = f"{currency} {float(low_num if low_num is not None else high_num):,.0f} {period}".strip()

            except (TypeError, ValueError):

                salary = html.escape(str(j.get("salary") or "Not disclosed"))

        posted = html.escape(str(j.get("posted_date") or "Not provided"))

        app_url = j.get("application_url", "")

        recruiter = j.get("recruiter_email", "")

        links = []

        if app_url and safe_public_url(app_url):

            links.append(f'<a href="{html.escape(app_url, quote=True)}">Apply for this job</a>')

        if recruiter and re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", recruiter):

            links.append(f'<a href="mailto:{html.escape(recruiter, quote=True)}">Email recruiter</a>')

        if not links:

            links.append("No application link or recruiter email was found.")

        skills = ", ".join(j["match"].get("matched_skills", [])[:12]) or "No direct skill matches detected"

        missing = ", ".join(j["match"].get("missing_requirements", [])[:8]) or "None identified"
        missing_education = ", ".join(j["match"].get("missing_education_requirements", [])[:5]) or "None identified"
        salary_priority_label = " · <b>Salary target met</b>" if j["match"].get("match_diagnostics", {}).get("salary_priority") else ""

        cards.append(f"""

        <section class="job">

          <div class="score" style="color:{score_color}">{score}% <small>ATS-style match</small></div>

          <h2>{title}</h2><div class="company">{company}</div>

          <div class="meta">{location} · Work arrangement: {arrangement} · Posted: {posted}</div>

          <p><b>Salary:</b> {salary}{salary_priority_label}</p>

          <p>{summary}</p>

          <p><b>Relevant skills:</b> {html.escape(skills)}</p>

          <p><b>Requirements not clearly evidenced in CV:</b> {html.escape(missing)}</p>
          <p><b>Education requirements not evidenced:</b> {html.escape(missing_education)}</p>
          <p><b>Partially supported requirements:</b> {html.escape(", ".join(j["match"].get("partially_supported_requirements", [])[:6]) or "None identified")}</p>
          {("<p><b>Semantic project evidence:</b> " + html.escape("; ".join(f'{x.get("label")}: {x.get("relevance")}' for x in j["match"].get("semantic_assessment", {}).get("relevant_projects", [])[:4])) + "</p>") if j["match"].get("semantic_assessment") else ""}
          <p class="actions">{' &nbsp; | &nbsp; '.join(links)}</p>

        </section>""")

    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">

    <style>

    body{{margin:0;background:#f3f5f8;color:#172033;font-family:Arial,Helvetica,sans-serif;line-height:1.5}}

    .wrap{{max-width:760px;margin:24px auto;padding:0 14px}}

    .header{{background:#172b4d;color:#fff;padding:24px;border-radius:12px 12px 0 0}}

    .header h1{{margin:0 0 6px;font-size:23px}} .header p{{margin:0;color:#dce5f2}}

    .job{{background:#fff;margin:14px 0;padding:20px;border:1px solid #e2e8f0;border-radius:10px}}

    .score{{font-size:27px;font-weight:700}} .score small{{font-size:12px;color:#64748b;font-weight:400}}

    h2{{font-size:19px;margin:8px 0 2px}} .company{{font-weight:700;color:#334155}}

    .meta{{font-size:13px;color:#64748b;margin:3px 0 12px}} .actions a{{color:#1457b8;font-weight:700}}

    .footer{{font-size:12px;color:#64748b;padding:12px 4px 28px}}

    </style></head><body><div class="wrap">

    <header class="header"><h1>Job Match Report</h1>

    <p>Candidate: Marcos Pereira · Source: {html.escape(CATEGORY_NAMES.get(source_category, source_category))} · {len(jobs)} matched role(s)</p></header>

    {''.join(cards)}

    <div class="footer">ATS-style estimate generated by your local job-matching tool. This is not an employer's ATS score or a guarantee of selection. Review the original posting before applying.</div>

    </div></body></html>"""



def send_report(service, jobs: list[dict], source_category: str):

    recipient = os.getenv("REPORT_TO", "ti.marcosfilipe@hotmail.com").strip()

    if not recipient:

        recipient = "ti.marcosfilipe@hotmail.com"

    subject = f"Job Match Report — {len(jobs)} role(s) found"

    body = build_html_report(jobs, source_category)

    from email.message import EmailMessage

    msg = EmailMessage()

    msg["To"] = recipient

    msg["Subject"] = subject

    msg.set_content("Your email client does not support HTML. Open this message in an HTML-capable email client.")

    msg.add_alternative(body, subtype="html")

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")

    if DRY_RUN:

        log.info("DRY_RUN: report not sent. Recipient=%s, jobs=%d", recipient, len(jobs))

        return False

    service.users().messages().send(userId="me", body={"raw": raw}).execute()

    return True



def _job_exclusion_reason(job: dict, profile: dict) -> str | None:
    title = str(job.get("title", "") or "").lower()
    searchable = " ".join([
        title, str(job.get("summary", "") or ""), str(job.get("description", "") or ""),
        " ".join(_as_text_list(job.get("requirements", []))),
    ]).lower()
    for excluded in _as_text_list(profile.get("excluded_titles", [])):
        if excluded.lower() in title:
            return f"excluded title: {excluded}"
    for excluded in _as_text_list(profile.get("excluded_keywords", [])):
        if excluded.lower() in searchable:
            return f"excluded keyword: {excluded}"
    return None


def process_one(service, message_id: str, label_id: str, ignored_label_id: str, profile: dict, conn: sqlite3.Connection):
    process_started = time.perf_counter()
    msg = get_message(service, message_id)
    payload = msg.get("payload", {})
    headers = headers_map(payload)
    sender = headers.get("from", "")

    # Inbox allowlist: filter by the actual From email address before body parsing
    # or any LLM/classification/extraction work. Everything else is archived
    # under the user-visible Gmail label "Ignored".
    if not is_allowed_sender(sender):
        move_to_ignored(service, message_id, ignored_label_id)
        log.info("Ignored email from %r; applied label '%s' and removed it from Inbox", sender, IGNORED_LABEL)
        return

    subject = headers.get("subject", "(no subject)")
    body = extract_body(payload)
    category = classify_email(sender, subject, body)
    log.info("Classified %s as %s: %s", message_id, category, subject[:100])

    if category == "other":
        mark_checked(service, message_id, label_id)
        conn.execute("INSERT OR REPLACE INTO processed_messages(message_id,category) VALUES(?,?)",
                     (message_id, category))
        conn.commit()
        return

    jobs = extract_jobs(category, sender, subject, body, profile)

    if jobs is None:
        log.warning(
            "Job extraction failed for %s; leaving message unlabelled for retry",
            message_id,
        )
        return

    new_jobs = []
    semantic_seconds = 0.0
    cache_hits = 0
    duplicates = 0
    for job in jobs:
        exclusion = _job_exclusion_reason(job, profile)
        if exclusion:
            log.info("JOB REJECTED: %s - %s at %s", exclusion, job.get("title"), job.get("company"))
            continue
        # Deduplicate before any expensive semantic inference.
        key = job_key(job)
        exists = conn.execute(
            "SELECT 1 FROM reported_jobs WHERE job_key=?", (key,)
        ).fetchone()
        if exists:
            duplicates += 1
            log.info("JOB REJECTED: duplicate - %s at %s", job.get("title"), job.get("company"))
            continue

        semantic_assessment = None
        if SEMANTIC_MATCHING_ENABLED:
            cache_key = _semantic_cache_key(job, profile)
            cached = None
            if SEMANTIC_CACHE_ENABLED:
                cached = conn.execute(
                    "SELECT assessment_json FROM semantic_cache WHERE cache_key=?", (cache_key,)
                ).fetchone()
            if cached:
                try:
                    semantic_assessment = json.loads(cached[0])
                    cache_hits += 1
                    log.info("SEMANTIC CACHE HIT: %s at %s", job.get("title", ""), job.get("company", ""))
                except (TypeError, json.JSONDecodeError):
                    semantic_assessment = None
            if semantic_assessment is None:
                semantic_started = time.perf_counter()
                semantic_assessment = evaluate_semantic_fit(job, profile)
                semantic_seconds += time.perf_counter() - semantic_started
                if semantic_assessment is not None and SEMANTIC_CACHE_ENABLED:
                    conn.execute(
                        "INSERT OR REPLACE INTO semantic_cache(cache_key,assessment_json) VALUES(?,?)",
                        (cache_key, json.dumps(semantic_assessment, ensure_ascii=False)),
                    )
                    conn.commit()
        job["match"] = score_job(job, profile, semantic_assessment=semantic_assessment)
        log.info(
            "JOB CANDIDATE: title='%s', company='%s', score=%d, threshold=%d, location='%s', arrangement='%s'",
            job.get("title", ""),
            job.get("company", ""),
            job["match"]["score"],
            MIN_SCORE,
            job.get("location", ""),
            job.get("work_arrangement", "unknown"),
        )

        if job["match"]["score"] < MIN_SCORE:
            log.info(
                "JOB REJECTED: score %d below threshold %d - %s at %s",
                job["match"]["score"], MIN_SCORE, job.get("title"), job.get("company"),
            )
        else:
            job["_job_key"] = key
            new_jobs.append(job)

    log.info("MATCH PERFORMANCE: extracted=%d, duplicates_skipped=%d, semantic_cache_hits=%d, semantic_llm_seconds=%.1f",
             len(jobs), duplicates, cache_hits, semantic_seconds)

    if new_jobs:
        sent = send_report(service, new_jobs, category)
        if sent:
            for job in new_jobs:
                conn.execute(
                    "INSERT OR IGNORE INTO reported_jobs(job_key,title,company) VALUES(?,?,?)",
                    (job["_job_key"], job.get("title", ""), job.get("company", "")),
                )
            conn.execute(
                "INSERT OR REPLACE INTO processed_messages(message_id,category) VALUES(?,?)",
                (message_id, category),
            )
            conn.commit()
            mark_checked(service, message_id, label_id)
            archive_message(service, message_id)
            log.info("Report sent; archived source message %s", message_id)
        else:
            log.info("Report not sent (dry run); source message left in Inbox")
    elif not jobs:
        # A confirmed empty alert is marked checked, but not archived.
        mark_checked(service, message_id, label_id)
        conn.execute(
            "INSERT OR REPLACE INTO processed_messages(message_id,category) VALUES(?,?)",
            (message_id, category),
        )
        conn.commit()
    else:
        # All extracted jobs were duplicates or below threshold. Keep in Inbox for review.
        log.info("No new qualifying jobs in %s; leaving it in Inbox", message_id)

def reset_history(service):

    """Clear SQLite processing/deduplication history and reset the Gmail scan label."""

    for suffix in ("", "-wal", "-shm"):

        path = DB_PATH + suffix

        if os.path.exists(path):

            os.remove(path)

    labels = service.users().labels().list(userId="me").execute().get("labels", [])

    label_id = next((item["id"] for item in labels if item["name"] == GMAIL_LABEL), None)

    if label_id:

        token = None

        while True:

            response = service.users().messages().list(

                userId="me", q=f"in:inbox label:{GMAIL_LABEL}", maxResults=500,

                pageToken=token

            ).execute()

            for message in response.get("messages", []):

                service.users().messages().modify(

                    userId="me", id=message["id"],

                    body={"removeLabelIds": [label_id]}

                ).execute()

            token = response.get("nextPageToken")

            if not token:

                break

    log.warning("Processing history and job deduplication reset. Previously reported jobs may be reported again.")



def run_cycle(rescan: bool = False):

    profile = load_profile()

    service = gmail_service()

    label_id = ensure_label(service)

    ignored_label_id = ensure_ignored_label(service)

    conn = db()

    messages = list_inbox(service, rescan=rescan)

    scan_mode = "all Inbox messages (--rescan)" if rescan else f"Inbox messages without {GMAIL_LABEL} label"

    log.info("Found %d %s", len(messages), scan_mode)

    for item in messages:

        try:

            process_one(service, item["id"], label_id, ignored_label_id, profile, conn)

        except (HttpError, Exception) as e:

            # Fail closed: never archive a source message after a processing/report error.

            log.exception("Failed processing message %s; leaving it in Inbox: %s", item["id"], e)

    conn.close()



def main():

    parser = argparse.ArgumentParser(description="Gmail job matcher using Open WebUI and Ollama")

    mode = parser.add_mutually_exclusive_group()

    mode.add_argument("--once", action="store_true", help="Run one normal scan and exit")

    mode.add_argument("--rescan", action="store_true", help="Recheck every Inbox message; keep duplicate-job protection")

    mode.add_argument("--reset", action="store_true", help="Clear SQLite history and Gmail checked labels, then run one scan")

    parser.add_argument("--dry-run", action="store_true", help="Do not send reports")

    args = parser.parse_args()

    global DRY_RUN

    if args.dry_run:

        DRY_RUN = True

    if args.reset:

        service = gmail_service()

        reset_history(service)

        run_cycle()

        return

    if args.rescan:

        run_cycle(rescan=True)

        return

    if args.once:

        run_cycle()

        return

    interval = int(os.getenv("CHECK_INTERVAL_SECONDS", "3600"))

    log.info("Starting hourly Gmail job matcher; interval=%s seconds", interval)

    while True:

        run_cycle()

        time.sleep(interval)



if __name__ == "__main__":

    main()
