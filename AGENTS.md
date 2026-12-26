# Project Agent Rules

## Build-and-Verify Workflow

When running `/build-and-verify` in this repository:

- **Worker (builder):** Use Claude Sonnet 5.6 (`claude-sonnet-5-6`) via T3 (`t3 thread start`) for implementation slices.
- **Reviewer (tester/reviewer):** Use Claude Opus 5.6 (`claude-opus-5-6`) via T3 (`t3 thread start`) to review and adversarially test changes before commit.
- **Master Review:** The orchestrating agent (Antigravity) performs the final master review of the diff, test results, and privacy checks before any change may be committed or pushed.

## Branching, Commit & PR Checkpoints

- **Feature branches by default:** Do all stage/feature work on a dedicated branch (e.g., `stage-1/foundation`, `stage-2/benchmark-harness`, `feat/<name>`). Never push unverified work directly to `main`.
- **Commit & push checkpoints:** Commit and push to the working branch frequently at every clean checkpoint — after each completed worker slice, after each reviewer fix cycle, and after each verified smoke/unit test — once privacy checks (`git status`, no screenshots/raw logs/personal data) pass.
- **PR to `main` gate:** Only open a pull request to merge into `main` when the full stage or feature is verified end-to-end and passes both the Opus 5.6 review and the Master Review.

## Privacy & Public Repo Guardrails

- This repository is **public**.
- Never commit iPhone screenshots (`*.png`, `*.jpg`, `*.jpeg`, `*.webp`), raw `stream-json` transcripts (`*.jsonl`), OCR dumps, or any personal device data under `runs/` or `tmp/`.
- Never modify iOS Settings during a read-only **Audit Run**; settings mutations are only allowed in an explicit, confirmation-gated **Apply Run**.

## Terminology

See [GLOSSARY.md](./GLOSSARY.md) for canonical project terms (`Battery Checklist`, `Control Backend`, `Audit Run`, `Apply Run`, `Benchmark Harness`).
