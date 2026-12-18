"""Phase 1 + Phase 2 benchmark for Flow's contextual developer vocabulary corrector.

Generates (once) a practical multi-accent audio benchmark under `.bench/dev_vocab/`
combining:
  1. Real recorded developer clips already in `.bench/` (acoustic, fan45_speech,
     fan55_speech, setup_speech).
  2. Multi-accent developer-dictation clips (macOS `say` in Indian, UK, AU, US voices)
     across K8s/infra, cloud, Python, Rust, JS/React/Angular, Auth/OAuth, DBs, Git/CI-CD.
  3. Ambiguous ordinary-English negative clips where developer terms must NOT fire
     ("These communities need support", "The apple pie tastes good",
     "How should I react to this", "Remove the rust from the door", etc.).
  4. A structured text-level corpus of known real ASR misrecognitions + ordinary-English
     negatives for precision / error-reduction / latency verification.

Runs stock Parakeet `v2-gpu` (Metal) and captures per-word ASR confidence scores on
every clip (dev positives, ambiguous negatives, and the 300-clip EDACC control), so
confidence and phonetic-similarity thresholds are swept from measured distributions.

Usage:
    uv run python scripts/dev_vocab_bench.py --generate --baseline
    uv run python scripts/dev_vocab_bench.py --evaluate
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from accent_bench import BENCH, load_wav, wer_counts  # noqa: E402
from flow import parakeet  # noqa: E402
from flow.clean import clean_speech  # noqa: E402
from flow.diag import bench_identity  # noqa: E402
from parakeet_bench import load_resampled  # noqa: E402

DEV_DIR = ROOT / ".bench" / "dev_vocab"
AUDIO_DIR = DEV_DIR / "audio"
MANIFEST_AUDIO = DEV_DIR / "manifest-dev-audio.jsonl"
MANIFEST_TEXT = DEV_DIR / "manifest-dev-text.jsonl"
BASELINE_OUT = DEV_DIR / "baseline-v2-gpu.json"
EDACC_SCORES_OUT = DEV_DIR / "edacc-v2-gpu-word-scores.json"

SR = 16000

# -- Benchmark definitions ----------------------------------------------------

REAL_CLIPS = [
    {
        "id": "real_acoustic",
        "wav": str(ROOT / ".bench" / "acoustic.wav"),
        "kind": "positive",
        "domain": "auth_security",
        "voice": "recorded",
        "ref": "Refactor the OAuth middleware to use PKCE instead of the implicit grant, then redeploy to staging.",
        "terms": ["OAuth", "PKCE", "implicit grant"],
    },
    {
        "id": "real_fan45",
        "wav": str(ROOT / ".bench" / "fan45_speech.wav"),
        "kind": "positive",
        "domain": "auth_security",
        "voice": "recorded",
        "ref": "Refactor the OAuth middleware to use PKCE instead of the implicit grant, then redeploy to staging.",
        "terms": ["OAuth", "PKCE", "implicit grant"],
    },
    {
        "id": "real_fan55",
        "wav": str(ROOT / ".bench" / "fan55_speech.wav"),
        "kind": "positive",
        "domain": "auth_security",
        "voice": "recorded",
        "ref": "Refactor the OAuth middleware to use PKCE instead of the implicit grant, then redeploy to staging.",
        "terms": ["OAuth", "PKCE", "implicit grant"],
    },
    {
        "id": "real_setup",
        "wav": str(ROOT / ".bench" / "setup_speech.wav"),
        "kind": "positive",
        "domain": "k8s_infra",
        "voice": "recorded",
        "ref": "The Kubernetes operator for Postgres needs an updated Helm chart before Priya reviews the pull request.",
        "terms": ["Kubernetes", "Postgres", "Helm"],
    },
]

DEV_AUDIO_PROMPTS: list[dict] = [
    # K8s / Infra
    {"id": "k8s_01", "domain": "k8s_infra", "ref": "Run kubectl apply on the Kubernetes deployment manifest and check the pod logs.", "terms": ["kubectl", "Kubernetes"]},
    {"id": "k8s_02", "domain": "k8s_infra", "ref": "Update the Helm chart values and restart the Nginx ingress controller.", "terms": ["Helm", "Nginx"]},
    {"id": "k8s_03", "domain": "k8s_infra", "ref": "Configure Prometheus and Grafana to scrape metrics from the Istio sidecar.", "terms": ["Prometheus", "Grafana", "Istio"]},
    {"id": "k8s_04", "domain": "k8s_infra", "ref": "Use ArgoCD to sync the Terraform state and the Kubernetes namespace.", "terms": ["ArgoCD", "Terraform", "Kubernetes"]},
    {"id": "k8s_05", "domain": "k8s_infra", "ref": "Build the Dockerfile with BuildKit and push the container image to the registry.", "terms": ["Dockerfile", "BuildKit"]},
    {"id": "k8s_06", "domain": "k8s_infra", "ref": "Check kubeconfig context before scaling the StatefulSet in staging.", "terms": ["kubeconfig", "StatefulSet"]},
    {"id": "k8s_07", "domain": "k8s_infra", "ref": "Run systemctl restart on containerd and inspect the YAML config.", "terms": ["systemctl", "containerd", "YAML"]},
    # Cloud / AWS / Azure / GCP
    {"id": "cloud_01", "domain": "cloud", "ref": "Deploy the Lambda function behind API Gateway and check CloudWatch logs.", "terms": ["Lambda", "CloudWatch"]},
    {"id": "cloud_02", "domain": "cloud", "ref": "Provision an EKS cluster with Terraform and store backups in S3.", "terms": ["EKS", "Terraform", "S3"]},
    {"id": "cloud_03", "domain": "cloud", "ref": "Set up Azure AKS with Key Vault secrets and a DynamoDB table.", "terms": ["AKS", "DynamoDB"]},
    {"id": "cloud_04", "domain": "cloud", "ref": "Configure Cloudflare Workers and a CloudFront distribution for static assets.", "terms": ["Cloudflare", "CloudFront"]},
    {"id": "cloud_05", "domain": "cloud", "ref": "Check the IAM role permissions for the EC2 instance and RDS snapshot.", "terms": ["IAM", "EC2", "RDS"]},
    # Python
    {"id": "py_01", "domain": "python", "ref": "Run pytest with coverage on the FastAPI endpoints and Pydantic schemas.", "terms": ["pytest", "FastAPI", "Pydantic"]},
    {"id": "py_02", "domain": "python", "ref": "Use uv sync to update pyproject.toml and run ruff format on the module.", "terms": ["pyproject.toml", "ruff"]},
    {"id": "py_03", "domain": "python", "ref": "Check mypy type errors in the SQLAlchemy models and Alembic migrations.", "terms": ["mypy", "SQLAlchemy", "Alembic"]},
    {"id": "py_04", "domain": "python", "ref": "Profile the PyTorch dataloader using NumPy arrays inside a virtualenv.", "terms": ["PyTorch", "NumPy", "virtualenv"]},
    {"id": "py_05", "domain": "python", "ref": "Add an asyncio semaphore in uvicorn workers to bound Celery tasks.", "terms": ["asyncio", "uvicorn", "Celery"]},
    # Rust
    {"id": "rust_01", "domain": "rust", "ref": "Run cargo clippy and cargo nextest on the Tokio async runtime.", "terms": ["clippy", "nextest", "Tokio"]},
    {"id": "rust_02", "domain": "rust", "ref": "Derive Serde serialize on the struct and update Cargo.toml dependencies.", "terms": ["Serde", "Cargo.toml"]},
    {"id": "rust_03", "domain": "rust", "ref": "Fix the borrow checker lifetime error in the Axum router handler.", "terms": ["Axum"]},
    {"id": "rust_04", "domain": "rust", "ref": "Use rustup to switch the toolchain and run rustfmt before pushing.", "terms": ["rustup", "rustfmt"]},
    # JS / TS / React / Angular
    {"id": "web_01", "domain": "js_ts_web", "ref": "Migrate the TypeScript frontend from Webpack to Vite with ESLint and Prettier.", "terms": ["TypeScript", "Webpack", "Vite", "ESLint", "Prettier"]},
    {"id": "web_02", "domain": "js_ts_web", "ref": "Fix the React useEffect hook in the Next.js layout component.", "terms": ["React", "useEffect", "Next.js"]},
    {"id": "web_03", "domain": "js_ts_web", "ref": "Install dependencies with pnpm and run Vitest and Playwright end to end tests.", "terms": ["pnpm", "Vitest", "Playwright"]},
    {"id": "web_04", "domain": "js_ts_web", "ref": "Update the Angular NgRx store and RxJS observables for the GraphQL query.", "terms": ["Angular", "NgRx", "RxJS", "GraphQL"]},
    {"id": "web_05", "domain": "js_ts_web", "ref": "Check tsconfig.json and package.json before bundling Tailwind CSS.", "terms": ["tsconfig.json", "package.json", "Tailwind"]},
    # Auth / OAuth / Security
    {"id": "auth_01", "domain": "auth_security", "ref": "Validate the OAuth JWT token using JWKS and OIDC discovery.", "terms": ["OAuth", "JWT", "JWKS", "OIDC"]},
    {"id": "auth_02", "domain": "auth_security", "ref": "Replace the implicit grant with authorization code flow and PKCE.", "terms": ["implicit grant", "PKCE"]},
    {"id": "auth_03", "domain": "auth_security", "ref": "Configure SAML SSO in Okta and rotate the mTLS certificate.", "terms": ["SAML", "SSO", "Okta", "mTLS"]},
    {"id": "auth_04", "domain": "auth_security", "ref": "Enable CORS headers and CSRF protection on the Keycloak callback.", "terms": ["CORS", "CSRF", "Keycloak"]},
    # Databases
    {"id": "db_01", "domain": "databases", "ref": "Add a Postgres index and cache hot queries in Redis.", "terms": ["Postgres", "Redis"]},
    {"id": "db_02", "domain": "databases", "ref": "Migrate the MySQL schema to PostgreSQL and verify the SQLite cache.", "terms": ["MySQL", "PostgreSQL", "SQLite"]},
    {"id": "db_03", "domain": "databases", "ref": "Check ClickHouse ingestion latency and Kafka consumer lag on MongoDB events.", "terms": ["ClickHouse", "Kafka", "MongoDB"]},
    {"id": "db_04", "domain": "databases", "ref": "Run Prisma migrate and inspect the DuckDB parquet export.", "terms": ["Prisma", "DuckDB", "Parquet"]},
    # Git / CI-CD
    {"id": "git_01", "domain": "git_cicd", "ref": "Run git rebase onto main and fix the GitHub Actions workflow YAML.", "terms": ["git rebase", "GitHub Actions", "YAML"]},
    {"id": "git_02", "domain": "git_cicd", "ref": "Cherry pick the hotfix commit and open a pull request in GitLab CI.", "terms": ["GitLab"]},
    {"id": "git_03", "domain": "git_cicd", "ref": "Check the gRPC protobuf definition and OpenAPI Swagger spec.", "terms": ["gRPC", "protobuf", "OpenAPI", "Swagger"]},
    {"id": "git_04", "domain": "git_cicd", "ref": "Verify the JSON payload and WebSocket handshake in Postman.", "terms": ["JSON", "WebSocket", "Postman"]},
]

NEGATIVE_AUDIO_PROMPTS: list[dict] = [
    {"id": "neg_01", "ref": "These communities need support."},
    {"id": "neg_02", "ref": "The apple pie tastes good."},
    {"id": "neg_03", "ref": "How should I react to this?"},
    {"id": "neg_04", "ref": "Remove the rust from the door."},
    {"id": "neg_05", "ref": "Let us go to the park after lunch."},
    {"id": "neg_06", "ref": "She wore a silver helm in the play."},
    {"id": "neg_07", "ref": "The chef served fresh spring rolls for dinner."},
    {"id": "neg_08", "ref": "He poured a flask of hot tea on the hike."},
    {"id": "neg_09", "ref": "Please pull the heavy wooden door shut before leaving."},
    {"id": "neg_10", "ref": "They watched pods of whales swimming off the coast."},
    {"id": "neg_11", "ref": "We should branch out into new neighborhoods this year."},
    {"id": "neg_12", "ref": "Check the log cabin roof before winter arrives."},
    {"id": "neg_13", "ref": "The postman dropped off two letters this morning."},
    {"id": "neg_14", "ref": "Can you grant me a few minutes to finish reading?"},
    {"id": "neg_15", "ref": "That loose thread on the jacket needs to be trimmed."},
    {"id": "neg_16", "ref": "The swift bird flew high over the river valley."},
    {"id": "neg_17", "ref": "A ruby ring sat inside the small velvet box."},
    {"id": "neg_18", "ref": "He threw the dart straight at the wooden board."},
    {"id": "neg_19", "ref": "She took an oath before the judge in the courtroom."},
    {"id": "neg_20", "ref": "Bake the bread until the crust turns golden brown."},
]

# Text-level benchmark: real-world ASR misrecognitions + hard ordinary-English negatives.
# Includes simulated low/high word confidences matching measured Parakeet v2-gpu distributions.
TEXT_BENCH_CASES: list[dict] = [
    # --- Positives: explicit known ASR misrecognitions in technical context ---
    {"id": "txt_pos_01", "kind": "positive", "domain": "auth_security",
     "heard": "Refactor the OAuth middleware to use EKCE instead of the implicit thread, then redeploy to staging.",
     "expected": "Refactor the OAuth middleware to use PKCE instead of the implicit grant, then redeploy to staging.",
     "low_conf_words": ["EKCE", "thread"]},
    {"id": "txt_pos_02", "kind": "positive", "domain": "auth_security",
     "heard": "Refactor the OAuth middleware to use PKCE instead of the implicit bread, then redeploy to staging.",
     "expected": "Refactor the OAuth middleware to use PKCE instead of the implicit grant, then redeploy to staging.",
     "low_conf_words": ["bread"]},
    {"id": "txt_pos_03", "kind": "positive", "domain": "auth_security",
     "heard": "Update DevOAT token validation to check JWKS and OIDC claims.",
     "expected": "Update the OAuth token validation to check JWKS and OIDC claims.",
     "low_conf_words": ["DevOAT"]},
    {"id": "txt_pos_04", "kind": "positive", "domain": "k8s_infra",
     "heard": "Deploy the Helm chart to the communities cluster using cube cuttle.",
     "expected": "Deploy the Helm chart to the Kubernetes cluster using kubectl.",
     "low_conf_words": ["communities", "cube", "cuttle"]},
    {"id": "txt_pos_05", "kind": "positive", "domain": "k8s_infra",
     "heard": "Run cube control get pods in the staging namespace.",
     "expected": "Run kubectl get pods in the staging namespace.",
     "low_conf_words": ["cube", "control"]},
    {"id": "txt_pos_06", "kind": "positive", "domain": "k8s_infra",
     "heard": "Restart the engine x ingress controller and check the yammel file.",
     "expected": "Restart the Nginx ingress controller and check the YAML file.",
     "low_conf_words": ["engine", "x", "yammel"]},
    {"id": "txt_pos_07", "kind": "positive", "domain": "k8s_infra",
     "heard": "Apply the terra form plan to provision the Kubernetes cluster.",
     "expected": "Apply the Terraform plan to provision the Kubernetes cluster.",
     "low_conf_words": ["terra", "form"]},
    {"id": "txt_pos_08", "kind": "positive", "domain": "k8s_infra",
     "heard": "Sync the Argo CD application and check the Prometheus metrics.",
     "expected": "Sync the ArgoCD application and check the Prometheus metrics.",
     "low_conf_words": ["Argo", "CD"]},
    {"id": "txt_pos_09", "kind": "positive", "domain": "python",
     "heard": "Run pie test on the Fast API endpoints and check my pie errors.",
     "expected": "Run pytest on the FastAPI endpoints and check mypy errors.",
     "low_conf_words": ["pie", "test", "Fast", "API", "my", "pie"]},
    {"id": "txt_pos_10", "kind": "positive", "domain": "python",
     "heard": "Install pie torch and num pie in the virtual env.",
     "expected": "Install PyTorch and NumPy in the virtualenv.",
     "low_conf_words": ["pie", "torch", "num", "pie", "virtual", "env"]},
    {"id": "txt_pos_11", "kind": "positive", "domain": "python",
     "heard": "Update pie project dot toml and run rough format on the SQL alchemy models.",
     "expected": "Update pyproject.toml and run ruff format on the SQLAlchemy models.",
     "low_conf_words": ["pie", "project", "rough", "alchemy"]},
    {"id": "txt_pos_12", "kind": "positive", "domain": "python",
     "heard": "Validate the request payload with pie dantic inside async i o.",
     "expected": "Validate the request payload with Pydantic inside asyncio.",
     "low_conf_words": ["pie", "dantic", "async"]},
    {"id": "txt_pos_13", "kind": "positive", "domain": "databases",
     "heard": "Migrate the my sequel tables to post gress and cache reads in red is.",
     "expected": "Migrate the MySQL tables to Postgres and cache reads in Redis.",
     "low_conf_words": ["sequel", "gress", "red", "is"]},
    {"id": "txt_pos_14", "kind": "positive", "domain": "databases",
     "heard": "Query the sequel light database and export a duck DB parquet file.",
     "expected": "Query the SQLite database and export a DuckDB Parquet file.",
     "low_conf_words": ["sequel", "light", "duck", "DB"]},
    {"id": "txt_pos_15", "kind": "positive", "domain": "databases",
     "heard": "Check post gray sequel replication lag and mongo DB indexes.",
     "expected": "Check PostgreSQL replication lag and MongoDB indexes.",
     "low_conf_words": ["gray", "sequel", "mongo"]},
    {"id": "txt_pos_16", "kind": "positive", "domain": "js_ts_web",
     "heard": "Configure type script with web pack and e s lint in the React app.",
     "expected": "Configure TypeScript with Webpack and ESLint in the React app.",
     "low_conf_words": ["type", "script", "web", "pack", "lint"]},
    {"id": "txt_pos_17", "kind": "positive", "domain": "js_ts_web",
     "heard": "Add a graph Q L resolver in the next j s frontend using tail wind.",
     "expected": "Add a GraphQL resolver in the Next.js frontend using Tailwind.",
     "low_conf_words": ["graph", "Q", "L", "next", "j", "s", "tail", "wind"]},
    {"id": "txt_pos_18", "kind": "positive", "domain": "js_ts_web",
     "heard": "Run v test and play right tests in the Angular repo.",
     "expected": "Run Vitest and Playwright tests in the Angular repo.",
     "low_conf_words": ["v", "test", "play", "right"]},
    {"id": "txt_pos_19", "kind": "positive", "domain": "rust",
     "heard": "Run cargo next test and cargo clippy on the Tokyo async server.",
     "expected": "Run cargo nextest and cargo clippy on the Tokio async server.",
     "low_conf_words": ["next", "test", "Tokyo"]},
    {"id": "txt_pos_20", "kind": "positive", "domain": "rust",
     "heard": "Add sir day deserialization to the rust crate in cargo dot toml.",
     "expected": "Add Serde deserialization to the rust crate in Cargo.toml.",
     "low_conf_words": ["sir", "day", "cargo"]},
    {"id": "txt_pos_21", "kind": "positive", "domain": "cloud",
     "heard": "Check cloud watch logs for the lambda function behind cloud front.",
     "expected": "Check CloudWatch logs for the Lambda function behind CloudFront.",
     "low_conf_words": ["cloud", "watch", "cloud", "front"]},
    {"id": "txt_pos_22", "kind": "positive", "domain": "cloud",
     "heard": "Create a dynamo DB table and attach an I am role to the EKS cluster.",
     "expected": "Create a DynamoDB table and attach an IAM role to the EKS cluster.",
     "low_conf_words": ["dynamo", "I", "am"]},
    {"id": "txt_pos_23", "kind": "positive", "domain": "git_cicd",
     "heard": "Parse the jason response from the g rpc endpoint and check the proto buff schema.",
     "expected": "Parse the JSON response from the gRPC endpoint and check the protobuf schema.",
     "low_conf_words": ["jason", "rpc", "proto", "buff"]},
    {"id": "txt_pos_24", "kind": "positive", "domain": "git_cicd",
     "heard": "Fix the git hub actions workflow and update the open API swagger docs.",
     "expected": "Fix the GitHub Actions workflow and update the OpenAPI Swagger docs.",
     "low_conf_words": ["git", "hub", "open", "API"]},
    {"id": "txt_pos_25", "kind": "positive", "domain": "auth_security",
     "heard": "Enable key cloak SAML SSO and verify the J W T signature.",
     "expected": "Enable Keycloak SAML SSO and verify the JWT signature.",
     "low_conf_words": ["key", "cloak", "J", "W", "T"]},
    # Phonetic fallback cases (low ASR confidence in active domain)
    {"id": "txt_pos_26", "kind": "positive", "domain": "k8s_infra",
     "heard": "Check the Kuburnetees pod status and Helm release.",
     "expected": "Check the Kubernetes pod status and Helm release.",
     "low_conf_words": ["Kuburnetees"]},
    {"id": "txt_pos_27", "kind": "positive", "domain": "k8s_infra",
     "heard": "Configure Prometheous alerts and Grafana dashboards for the cluster.",
     "expected": "Configure Prometheus alerts and Grafana dashboards for the cluster.",
     "low_conf_words": ["Prometheous"]},
    {"id": "txt_pos_28", "kind": "positive", "domain": "python",
     "heard": "Run Pydantick validation inside the FastAPI endpoint.",
     "expected": "Run Pydantic validation inside the FastAPI endpoint.",
     "low_conf_words": ["Pydantick"]},
    {"id": "txt_pos_29", "kind": "positive", "domain": "databases",
     "heard": "Check Postgress connection pooling and Redis latency.",
     "expected": "Check Postgres connection pooling and Redis latency.",
     "low_conf_words": ["Postgress"]},
    {"id": "txt_pos_30", "kind": "positive", "domain": "js_ts_web",
     "heard": "Update the Typeskript config and run ESLint on the React app.",
     "expected": "Update the TypeScript config and run ESLint on the React app.",
     "low_conf_words": ["Typeskript"]},
    # --- Negatives: ambiguous ordinary-English sentences (MUST NOT CHANGE) ---
    {"id": "txt_neg_01", "kind": "negative", "heard": "These communities need support.", "expected": "These communities need support."},
    {"id": "txt_neg_02", "kind": "negative", "heard": "The apple pie tastes good.", "expected": "The apple pie tastes good."},
    {"id": "txt_neg_03", "kind": "negative", "heard": "How should I react to this?", "expected": "How should I react to this?"},
    {"id": "txt_neg_04", "kind": "negative", "heard": "Remove the rust from the door.", "expected": "Remove the rust from the door."},
    {"id": "txt_neg_05", "kind": "negative", "heard": "Jason called about the implicit bread recipe.", "expected": "Jason called about the implicit bread recipe."},
    {"id": "txt_neg_06", "kind": "negative", "heard": "We are flying to Tokyo next week for vacation.", "expected": "We are flying to Tokyo next week for vacation."},
    {"id": "txt_neg_07", "kind": "negative", "heard": "That thread on your sleeve is loose.", "expected": "That thread on your sleeve is loose."},
    {"id": "txt_neg_08", "kind": "negative", "heard": "Can you grant me a quick favor?", "expected": "Can you grant me a quick favor?"},
    {"id": "txt_neg_09", "kind": "negative", "heard": "The pie test at the bakery went well.", "expected": "The pie test at the bakery went well."},
    {"id": "txt_neg_10", "kind": "negative", "heard": "The red is too bright for this living room.", "expected": "The red is too bright for this living room."},
    {"id": "txt_neg_11", "kind": "negative", "heard": "We had a rough morning in traffic.", "expected": "We had a rough morning in traffic."},
    {"id": "txt_neg_12", "kind": "negative", "heard": "Let us go to the store before it rains.", "expected": "Let us go to the store before it rains."},
    {"id": "txt_neg_13", "kind": "negative", "heard": "The chef added celery to the soup.", "expected": "The chef added celery to the soup."},
    {"id": "txt_neg_14", "kind": "negative", "heard": "She took the helm of the sailboat.", "expected": "She took the helm of the sailboat."},
    {"id": "txt_neg_15", "kind": "negative", "heard": "He poured coffee from a metal flask.", "expected": "He poured coffee from a metal flask."},
    {"id": "txt_neg_16", "kind": "negative", "heard": "A swift wind blew across the open field.", "expected": "A swift wind blew across the open field."},
    {"id": "txt_neg_17", "kind": "negative", "heard": "My sequel to the novel is almost done.", "expected": "My sequel to the novel is almost done."},
    {"id": "txt_neg_18", "kind": "negative", "heard": "She wore a ruby necklace to the wedding.", "expected": "She wore a ruby necklace to the wedding."},
    {"id": "txt_neg_19", "kind": "negative", "heard": "I am going to watch the clouds roll in.", "expected": "I am going to watch the clouds roll in."},
    {"id": "txt_neg_20", "kind": "negative", "heard": "He played right field in high school baseball.", "expected": "He played right field in high school baseball."},
    {"id": "txt_neg_21", "kind": "negative", "heard": "Jason met Priya at the coffee shop on Tuesday.", "expected": "Jason met Priya at the coffee shop on Tuesday."},
    {"id": "txt_neg_22", "kind": "negative", "heard": "The communities along the coast built a new pier.", "expected": "The communities along the coast built a new pier."},
    {"id": "txt_neg_23", "kind": "negative", "heard": "Check the spring weather forecast for next week.", "expected": "Check the spring weather forecast for next week."},
    {"id": "txt_neg_24", "kind": "negative", "heard": "The postman delivered a package to the front porch.", "expected": "The postman delivered a package to the front porch."},
    {"id": "txt_neg_25", "kind": "negative", "heard": "The dart landed right on the edge of the board.", "expected": "The dart landed right on the edge of the board."},
    {"id": "txt_neg_26", "kind": "negative", "heard": "A tailwind helped the cyclists finish early.", "expected": "A tailwind helped the cyclists finish early."},
    {"id": "txt_neg_27", "kind": "negative", "heard": "The prisma of light on the wall looked nice.", "expected": "The prisma of light on the wall looked nice."},
    {"id": "txt_neg_28", "kind": "negative", "heard": "They need a strong key cloak for the winter costume.", "expected": "They need a strong key cloak for the winter costume."},
    {"id": "txt_neg_29", "kind": "negative", "heard": "We saw a duck by the pond near the trail.", "expected": "We saw a duck by the pond near the trail."},
    {"id": "txt_neg_30", "kind": "negative", "heard": "Sir day was a typo in his history notes.", "expected": "Sir day was a typo in his history notes."},
]


def _pick_voices() -> list[str]:
    """Choose available macOS TTS voices spanning Indian, UK, AU, and US English."""
    out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, check=True).stdout
    available = {line.split()[0] for line in out.splitlines() if line.strip()}
    preferred = ["Aman", "Rishi", "Daniel", "Karen", "Samantha", "Alex", "Fred"]
    chosen = [v for v in preferred if v in available]
    return chosen or ["Daniel"]


def _synth_wav(text: str, voice: str, out_wav: Path) -> None:
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".aiff", delete=False) as tmp:
        aiff = Path(tmp.name)
    try:
        subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)
        subprocess.run(
            ["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(out_wav)],
            check=True,
        )
    finally:
        aiff.unlink(missing_ok=True)


def generate_dataset() -> None:
    DEV_DIR.mkdir(parents=True, exist_ok=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    voices = _pick_voices()
    print(f"Generating dev_vocab audio clips with voices: {voices}", flush=True)

    rows: list[dict] = []
    for item in REAL_CLIPS:
        if Path(item["wav"]).exists():
            rows.append(dict(item))

    # Synthesize each dev prompt with an Indian-accent voice (first) + rotating non-Indian voice
    for idx, item in enumerate(DEV_AUDIO_PROMPTS):
        voice = voices[idx % len(voices)]
        wav = AUDIO_DIR / f"{item['id']}_{voice.lower()}.wav"
        if not wav.exists():
            _synth_wav(item["ref"], voice, wav)
        rows.append({
            "id": item["id"],
            "wav": str(wav),
            "kind": "positive",
            "domain": item["domain"],
            "voice": voice,
            "ref": item["ref"],
            "terms": item["terms"],
        })

    for idx, item in enumerate(NEGATIVE_AUDIO_PROMPTS):
        voice = voices[idx % len(voices)]
        wav = AUDIO_DIR / f"{item['id']}_{voice.lower()}.wav"
        if not wav.exists():
            _synth_wav(item["ref"], voice, wav)
        rows.append({
            "id": item["id"],
            "wav": str(wav),
            "kind": "negative",
            "domain": "general",
            "voice": voice,
            "ref": item["ref"],
            "terms": [],
        })

    with MANIFEST_AUDIO.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")

    with MANIFEST_TEXT.open("w", encoding="utf-8") as fh:
        for row in TEXT_BENCH_CASES:
            fh.write(json.dumps(row) + "\n")

    print(f"Wrote {len(rows)} audio cases -> {MANIFEST_AUDIO}")
    print(f"Wrote {len(TEXT_BENCH_CASES)} text cases -> {MANIFEST_TEXT}")


def _baseline_path(variant: str) -> Path:
    return DEV_DIR / f"baseline-{variant}.json"


def _edacc_scores_path(variant: str) -> Path:
    return DEV_DIR / f"edacc-{variant}-word-scores.json"


def _decode_with_word_scores(model, audio: np.ndarray) -> tuple[str, list[dict], float]:
    t0 = time.perf_counter()
    if isinstance(model, parakeet._Helper):
        answer = model.recognise(audio)
        took = time.perf_counter() - t0
        raw = (answer.get("text") or "").strip()
        scores = parakeet.helper_word_scores(answer.get("words"))
        return raw, scores, took
    result = model.recognize(audio, sample_rate=SR)
    took = time.perf_counter() - t0
    raw = (getattr(result, "text", "") or "").strip()
    scores = parakeet.token_word_scores(result)
    return raw, scores, took


def _norm_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", text.lower())


def run_baseline(variant: str = "v2-gpu", include_edacc: bool = True) -> None:
    if not MANIFEST_AUDIO.exists():
        generate_dataset()

    is_gpu = parakeet.is_gpu(variant)
    backend = parakeet.gpu_backend()[0] if is_gpu else "cpu"
    model = parakeet.load_model(variant, backend=backend if is_gpu else None)
    try:
        # Warm-up
        for _ in range(2):
            _decode_with_word_scores(model, np.zeros(SR, np.float32))

        audio_rows = [json.loads(line) for line in MANIFEST_AUDIO.read_text(encoding="utf-8").splitlines() if line.strip()]
        results = []
        miss_confs: list[float] = []
        hit_tech_confs: list[float] = []
        neg_word_confs: list[float] = []

        for row in audio_rows:
            audio = load_resampled(Path(row["wav"]))
            raw, scores, took = _decode_with_word_scores(model, audio)
            cleaned = clean_speech(raw)
            errs, words = wer_counts(row["ref"], cleaned)

            ref_lower = row["ref"].lower()
            ref_tokens = set(_norm_words(row["ref"]))
            term_tokens = {t.lower() for term in row.get("terms", []) for t in _norm_words(term)}

            # Classify per-word confidences for threshold sweeping
            for ws in scores:
                w_norm = "".join(_norm_words(ws["word"]))
                conf = float(ws["score"])
                if row["kind"] == "negative":
                    neg_word_confs.append(conf)
                else:
                    if w_norm and w_norm not in ref_tokens:
                        miss_confs.append(conf)
                    elif w_norm in term_tokens:
                        hit_tech_confs.append(conf)

            # Check term misses (case-insensitive substring/word check)
            missed_terms = [
                term for term in row.get("terms", [])
                if term.lower() not in cleaned.lower()
            ]
            results.append({
                **row,
                "raw": raw,
                "cleaned": cleaned,
                "word_scores": scores,
                "decode_s": took,
                "wer_errors": errs,
                "wer_words": words,
                "missed_terms": missed_terms,
            })

        def _pcts(vals: list[float]) -> dict:
            if not vals:
                return {"n": 0}
            arr = np.asarray(vals, dtype=np.float64)
            return {
                "n": len(vals),
                "min": float(np.min(arr)),
                "p10": float(np.percentile(arr, 10)),
                "p25": float(np.percentile(arr, 25)),
                "p50": float(np.percentile(arr, 50)),
                "p75": float(np.percentile(arr, 75)),
                "p90": float(np.percentile(arr, 90)),
                "max": float(np.max(arr)),
            }

        pos = [r for r in results if r["kind"] == "positive"]
        neg = [r for r in results if r["kind"] == "negative"]
        total_terms = sum(len(r["terms"]) for r in pos)
        total_missed = sum(len(r["missed_terms"]) for r in pos)

        summary = {
            "variant": variant,
            "backend": backend,
            "positive_clips": len(pos),
            "negative_clips": len(neg),
            "total_terms": total_terms,
            "missed_terms": total_missed,
            "term_error_rate": total_missed / total_terms if total_terms else 0.0,
            "positive_wer_pct": 100.0 * sum(r["wer_errors"] for r in pos) / max(1, sum(r["wer_words"] for r in pos)),
            "negative_wer_pct": 100.0 * sum(r["wer_errors"] for r in neg) / max(1, sum(r["wer_words"] for r in neg)),
            "conf_misrecognized_words": _pcts(miss_confs),
            "conf_correct_tech_words": _pcts(hit_tech_confs),
            "conf_negative_ordinary_words": _pcts(neg_word_confs),
        }

        _baseline_path(variant).write_text(
            json.dumps({"identity": bench_identity(device=backend), "summary": summary, "clips": results}, indent=2),
            encoding="utf-8",
        )
        print(f"\n=== Stock {variant} Dev-Vocab Audio Baseline ===")
        print(json.dumps(summary, indent=2))
        print("\n--- Clips with missed technical terms ---")
        low_bar = 0.90 if is_gpu else -0.15
        for r in pos:
            if r["missed_terms"]:
                low = [(w["word"], round(w["score"], 3)) for w in r["word_scores"] if w["score"] < low_bar]
                print(f"  [{r['id']} ({r['voice']})] missed={r['missed_terms']}")
                print(f"    ref  : {r['ref']}")
                print(f"    heard: {r['cleaned']}")
                print(f"    low<{low_bar}: {low}")

        if include_edacc:
            print("\nCapturing per-word scores on 300-clip EDACC control...", flush=True)
            edacc_rows = [json.loads(line) for line in (BENCH / "manifest-edacc.jsonl").open(encoding="utf-8")]
            edacc_clips = []
            edacc_confs = []
            for row in edacc_rows:
                audio = load_wav(BENCH / row["wav"])
                raw, scores, took = _decode_with_word_scores(model, audio)
                cleaned = clean_speech(raw)
                errs, words = wer_counts(row["ref"], cleaned)
                edacc_confs.extend(float(w["score"]) for w in scores)
                edacc_clips.append({
                    "wav": row["wav"],
                    "group": row["group"],
                    "ref": row["ref"],
                    "raw": raw,
                    "cleaned": cleaned,
                    "word_scores": scores,
                    "wer_errors": errs,
                    "wer_words": words,
                })
            edacc_summary = {
                "clips": len(edacc_clips),
                "errors_per_100": 100.0 * sum(c["wer_errors"] for c in edacc_clips) / max(1, sum(c["wer_words"] for c in edacc_clips)),
                "word_conf_dist": _pcts(edacc_confs),
            }
            _edacc_scores_path(variant).write_text(
                json.dumps({"identity": bench_identity(device=backend), "summary": edacc_summary, "clips": edacc_clips}, indent=1),
                encoding="utf-8",
            )
            print("EDACC control summary:", json.dumps(edacc_summary, indent=2))
    finally:
        if isinstance(model, parakeet._Helper):
            model.stop()


def _score_edits_positionally(
    ref: str, before: str, after: str
) -> list[tuple[str, str, bool]]:
    """Score each individual edit positionally against `ref` (no substring blind spot).

    An edit is a true positive iff applying it in isolation strictly reduces `wer_counts`
    against `ref`, or preserves WER while improving exact case alignment against `ref`.
    """
    a, b = before.split(), after.split()
    sm = difflib.SequenceMatcher(None, a, b)
    eb, _ = wer_counts(ref, before)
    ref_words = ref.split()
    case_before = difflib.SequenceMatcher(None, ref_words, a).ratio()
    scored: list[tuple[str, str, bool]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        old = " ".join(a[i1:i2])
        new = " ".join(b[j1:j2])
        single_words = a[:i1] + b[j1:j2] + a[i2:]
        single_text = " ".join(single_words)
        ea, _ = wer_counts(ref, single_text)
        if ea < eb:
            ok = True
        elif ea > eb:
            ok = False
        else:
            case_after = difflib.SequenceMatcher(None, ref_words, single_words).ratio()
            ok = case_after > case_before
        scored.append((old, new, ok))
    return scored


def evaluate(
    word_conf_max: float | None = None,
    phonetic_min_sim: float | None = None,
    *,
    variant: str = "v2-gpu",
    token_logprob_max: float | None = None,
    verbose: bool = True,
) -> dict:
    from flow.dev_vocab import (
        DEFAULT_PHONETIC_MIN_SIM,
        DEFAULT_TOKEN_LOGPROB_MAX,
        DEFAULT_WORD_CONF_MAX,
        VOCAB_PATH,
        DevVocabCorrector,
    )

    baseline_path = _baseline_path(variant)
    edacc_path = _edacc_scores_path(variant)
    if not baseline_path.exists():
        raise SystemExit(f"Run --baseline --variant {variant} first to create {baseline_path}")

    wc = DEFAULT_WORD_CONF_MAX if word_conf_max is None else word_conf_max
    tlp = DEFAULT_TOKEN_LOGPROB_MAX if token_logprob_max is None else token_logprob_max
    ps = DEFAULT_PHONETIC_MIN_SIM if phonetic_min_sim is None else phonetic_min_sim
    corrector = DevVocabCorrector.from_file(
        VOCAB_PATH, word_conf_max=wc, token_logprob_max=tlp, phonetic_min_sim=ps,
    )

    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    clips = baseline["clips"]
    pos_clips = [c for c in clips if c["kind"] == "positive"]
    neg_clips = [c for c in clips if c["kind"] == "negative"]

    # 1. Audio positives & negatives + latency
    latencies_ms: list[float] = []
    audio_missed_before = 0
    audio_missed_after = 0
    audio_total_terms = 0
    audio_pos_err_before = 0
    audio_pos_err_after = 0
    audio_pos_words = 0
    audio_neg_changed = 0
    audio_tp = 0
    audio_fp = 0
    audio_edit_tp = 0
    audio_edit_fp = 0

    for c in pos_clips:
        t0 = time.perf_counter()
        out = corrector.apply(c["cleaned"], word_scores=c["word_scores"])
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        audio_total_terms += len(c["terms"])
        before_miss = [t for t in c["terms"] if t.lower() not in c["cleaned"].lower()]
        after_miss = [t for t in c["terms"] if t.lower() not in out.lower()]
        audio_missed_before += len(before_miss)
        audio_missed_after += len(after_miss)

        eb, wb = wer_counts(c["ref"], c["cleaned"])
        ea, _ = wer_counts(c["ref"], out)
        audio_pos_err_before += eb
        audio_pos_err_after += ea
        audio_pos_words += wb

        for old, new, ok in _score_edits_positionally(c["ref"], c["cleaned"], out):
            if ok:
                audio_edit_tp += 1
            else:
                audio_edit_fp += 1
                if verbose:
                    print(f"  [AUDIO EDIT FP] {c['id']}: {old!r} -> {new!r}")

        if out != c["cleaned"]:
            # Count whether the edit improved or degraded the clip
            if len(after_miss) < len(before_miss) or ea < eb:
                audio_tp += max(1, len(before_miss) - len(after_miss))
            elif ea > eb:
                audio_fp += 1
                if verbose:
                    print(f"  [AUDIO POS FP] {c['id']}: {c['cleaned']!r} -> {out!r}")
            else:
                # Case-only or neutral technical normalization matching ref
                if any(t in out and t not in c["cleaned"] for t in c["terms"]):
                    audio_tp += 1

    for c in neg_clips:
        t0 = time.perf_counter()
        out = corrector.apply(c["cleaned"], word_scores=c["word_scores"])
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        if out != c["cleaned"]:
            audio_neg_changed += 1
            audio_fp += 1
            audio_edit_fp += max(1, len(_score_edits_positionally(c["ref"], c["cleaned"], out)))
            if verbose:
                print(f"  [AUDIO NEG FP] {c['id']}: {c['cleaned']!r} -> {out!r}")

    # 2. Text corpus (positives + negatives)
    text_rows = [json.loads(line) for line in MANIFEST_TEXT.read_text(encoding="utf-8").splitlines() if line.strip()]
    text_pos_total = 0
    text_pos_exact = 0
    text_pos_improved = 0
    text_neg_changed = 0
    text_tp = 0
    text_fp = 0

    for r in text_rows:
        low_set = {w.lower() for w in r.get("low_conf_words", [])}
        ws = [
            {"word": w, "score": 0.48 if w.strip(".,!?;:").lower() in low_set else 0.98, "scale": "word"}
            for w in r["heard"].split()
        ]
        t0 = time.perf_counter()
        out = corrector.apply(r["heard"], word_scores=ws)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        if r["kind"] == "positive":
            text_pos_total += 1
            if out == r["expected"]:
                text_pos_exact += 1
                text_pos_improved += 1
                text_tp += 1
            else:
                eb, _ = wer_counts(r["expected"], r["heard"])
                ea, _ = wer_counts(r["expected"], out)
                if ea < eb:
                    text_pos_improved += 1
                    text_tp += 1
                elif out != r["heard"] and ea > eb:
                    text_fp += 1
                    if verbose:
                        print(f"  [TEXT POS FP] {r['id']}: {r['heard']!r} -> {out!r} (exp {r['expected']!r})")
                elif verbose:
                    print(f"  [TEXT POS MISS] {r['id']}: {r['heard']!r} -> {out!r} (exp {r['expected']!r})")
        else:
            if out != r["heard"]:
                text_neg_changed += 1
                text_fp += 1
                if verbose:
                    print(f"  [TEXT NEG FP] {r['id']}: {r['heard']!r} -> {out!r}")

    # 3. 300-clip EDACC general English control
    edacc_before_wer = 0.0
    edacc_after_wer = 0.0
    edacc_changed = 0
    edacc_fp = 0
    if edacc_path.exists():
        edacc = json.loads(edacc_path.read_text(encoding="utf-8"))
        eb_sum = ea_sum = w_sum = 0
        for c in edacc["clips"]:
            t0 = time.perf_counter()
            out = corrector.apply(c["cleaned"], word_scores=c["word_scores"])
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            eb = c["wer_errors"]
            ea, w = wer_counts(c["ref"], out)
            eb_sum += eb
            ea_sum += ea
            w_sum += w
            if out != c["cleaned"]:
                edacc_changed += 1
                if ea > eb:
                    edacc_fp += 1
                if verbose:
                    print(f"  [EDACC CHG] {c['wav']} (err {eb}->{ea}): {c['cleaned']!r} -> {out!r}")
        edacc_before_wer = 100.0 * eb_sum / max(1, w_sum)
        edacc_after_wer = 100.0 * ea_sum / max(1, w_sum)

    total_tp = audio_tp + text_tp
    total_fp = audio_fp + text_fp + edacc_fp
    precision = total_tp / (total_tp + total_fp) if (total_tp + total_fp) else 1.0
    edit_denom = audio_edit_tp + audio_edit_fp
    edit_precision = audio_edit_tp / edit_denom if edit_denom else 1.0
    audio_err_red = (
        (audio_missed_before - audio_missed_after) / audio_missed_before
        if audio_missed_before else 0.0
    )

    metrics = {
        "variant": variant,
        "word_conf_max": wc,
        "token_logprob_max": tlp,
        "phonetic_min_sim": ps,
        "audio_missed_before": audio_missed_before,
        "audio_missed_after": audio_missed_after,
        "audio_term_error_reduction_pct": round(100.0 * audio_err_red, 2),
        "audio_pos_wer_before": round(100.0 * audio_pos_err_before / max(1, audio_pos_words), 2),
        "audio_pos_wer_after": round(100.0 * audio_pos_err_after / max(1, audio_pos_words), 2),
        "audio_edit_tp": audio_edit_tp,
        "audio_edit_fp": audio_edit_fp,
        "audio_edit_precision_pct": round(100.0 * edit_precision, 2),
        "audio_neg_changed": audio_neg_changed,
        "text_pos_exact": f"{text_pos_exact}/{text_pos_total}",
        "text_neg_changed": text_neg_changed,
        "edacc_wer_before": round(edacc_before_wer, 3),
        "edacc_wer_after": round(edacc_after_wer, 3),
        "edacc_wer_delta_pp": round(edacc_after_wer - edacc_before_wer, 4),
        "edacc_clips_changed": edacc_changed,
        "precision_pct": round(100.0 * precision, 2),
        "latency_p50_ms": round(float(np.percentile(latencies_ms, 50)), 4),
        "latency_p95_ms": round(float(np.percentile(latencies_ms, 95)), 4),
    }
    if verbose:
        print("\n=== Dev-Vocab Corrector Evaluation ===")
        print(json.dumps(metrics, indent=2))
    return metrics


def sweep(variant: str = "v2-gpu") -> None:
    if parakeet.is_gpu(variant):
        print(f"{'wc_max':>6} {'sim':>5} {'aud_red%':>8} {'txt_ok':>7} {'neg_fp':>6} {'edacc_d':>8} {'prec%':>7} {'p95ms':>7}")
        for wc in (0.52, 0.58, 0.62, 0.68, 0.75):
            for ps in (0.74, 0.78, 0.82, 0.86):
                m = evaluate(wc, ps, variant=variant, verbose=False)
                neg_fp = m["audio_neg_changed"] + m["text_neg_changed"] + m["edacc_clips_changed"]
                print(
                    f"{wc:6.2f} {ps:5.2f} {m['audio_term_error_reduction_pct']:8.2f} "
                    f"{m['text_pos_exact']:>7} {neg_fp:6d} {m['edacc_wer_delta_pp']:+8.4f} "
                    f"{m['precision_pct']:7.2f} {m['latency_p95_ms']:7.4f}"
                )
    else:
        print(f"{'tlp':>6} {'sim':>5} {'aud_red%':>8} {'txt_ok':>7} {'neg_fp':>6} {'edacc_d':>8} {'prec%':>7} {'p95ms':>7}")
        for tlp in (-0.80, -0.65, -0.55, -0.48, -0.40):
            for ps in (0.74, 0.75, 0.78, 0.82):
                m = evaluate(phonetic_min_sim=ps, variant=variant, token_logprob_max=tlp, verbose=False)
                neg_fp = m["audio_neg_changed"] + m["text_neg_changed"] + m["edacc_clips_changed"]
                print(
                    f"{tlp:6.2f} {ps:5.2f} {m['audio_term_error_reduction_pct']:8.2f} "
                    f"{m['text_pos_exact']:>7} {neg_fp:6d} {m['edacc_wer_delta_pp']:+8.4f} "
                    f"{m['precision_pct']:7.2f} {m['latency_p95_ms']:7.4f}"
                )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--generate", action="store_true", help="Generate/refresh dev_vocab audio & text manifests")
    ap.add_argument("--baseline", action="store_true", help="Run stock Parakeet baseline and save per-word scores")
    ap.add_argument("--evaluate", action="store_true", help="Evaluate DevVocabCorrector against saved baseline")
    ap.add_argument("--sweep", action="store_true", help="Sweep confidence and phonetic similarity thresholds")
    ap.add_argument("--skip-edacc", action="store_true", help="Skip 300-clip EDACC capture during --baseline")
    ap.add_argument("--variant", default="v2-gpu")
    args = ap.parse_args()

    if args.generate:
        generate_dataset()
    if args.baseline:
        run_baseline(args.variant, include_edacc=not args.skip_edacc)
    if args.sweep:
        sweep(args.variant)
    if args.evaluate:
        evaluate(variant=args.variant, verbose=True)
    if not (args.generate or args.baseline or args.evaluate or args.sweep):
        ap.print_help()


if __name__ == "__main__":
    main()
