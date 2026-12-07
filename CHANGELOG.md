# Changelog

## 0.4.2 — 2026-12-07

### Pro-gated pytest test-generation template

- Added the `add_tests` template with explicit read-before-write instructions, test-only scope,
  deterministic/offline test guidance, and mandatory `run_tests` verification.
- Added `AgentConfig.pro`, defaulting to `false`, with YAML and `OIKENTIC_PRO` overrides and
  strict boolean validation.
- Gated the new template behind `pro: true`; template listings hide it unless Pro is enabled.
- Documented that `pro` is a local feature switch, not signed-license verification.

### Verification

- Baseline: 263 tests passed. Post-change: 269 tests passed with warnings treated as errors; total coverage 81.98%.

## 0.4.1 — 2026-12-07

### Structured planning prompt

- Updated the planning prompt to require 3-8 ordered, concrete steps using the JSON shape
  `{"steps":[{"description":"..."}, ...]}`.
- Required the first step to inspect files and the final step to run tests; descriptions follow the
  user's language.
- Added strict validation for per-step object shape, unique descriptions, step count, inspection-first
  and test-last ordering, including Arabic and English instructions.
- Preserved the existing `Planner.plan()` return type (`list[str]`) so the execution loop remains
  compatible while consuming the new JSON schema.

### Verification

- 263 tests passed with warnings treated as errors; package coverage measured 81.85%.
- Compilation, release archive checks, extracted ZIP tests, offline wheel build/install, and prompt resource loading passed.
- Real Ollama inference and Ruff/Mypy remain unverified locally; see `RELEASE_VERIFICATION.md`.

## 0.4.0 — 2026-12-07

### End-to-end agent runtime

- Added `Planner.plan(task)` with strict JSON `{steps: [...]}` validation and a 3-8 step bound.
- Added action selection directly from `ContextBuilder` messages, with strict tool allowlisting and one corrective retry.
- Added the modern `AgentLoop(llm, tools, safety, context, logger, max_steps=15)` API. It plans first, executes one registered action per cycle, records observations, and returns `ok`, `steps`, `summary`, and `plan`.
- Preserved the prior configuration-based loop API through a compatibility adapter.
- Connected CLI `run` to the new runtime; `doctor` checks workspace, local Ollama API, and configured model.
- Changed interactive approvals to `y/N` (accepting `y` or `yes`; all other inputs deny).
- Added the plan prompt and included it in release archive verification.
- Added local HTTP integration tests covering CLI `doctor`, CLI `run`, file creation, Python execution, finish, and JSONL run logs.

### Security boundary

- App-owned HTTP requests use only the configured model endpoint, with ambient proxy inheritance and redirects disabled. Approved child scripts are not an OS network sandbox and can still access network resources under the host account; strict egress control requires OS/container firewall policy.

### Verification

- 257 tests passed with warnings treated as errors; package coverage measured 81.77% (80% CI floor).
- `compileall`, CLI version/help, wheel build, offline wheel installation, prompt-resource checks,
  release archive validation, and the full test suite from the extracted ZIP passed.
- Local HTTP integration tests passed for the `doctor` and `run` flows using a mock Ollama-compatible
  endpoint bound to loopback. A real Ollama binary/daemon was not available for inference testing.
- Ruff/Mypy and the cross-platform Python/OS CI matrix remain unexecuted locally; see
  `RELEASE_VERIFICATION.md` for the exact limits and network-security boundary.

## 0.3.1 — 2026-12-07

### Correctness and security fixes

- Added bounded descriptor-based file reads with regular-file, hard-link, no-follow, and
  in-flight size checks; used these reads for search fallback, test discovery, npm metadata,
  script approval, and pytest review.
- Fixed approval digest mismatches for CRLF files by hashing original bytes rather than
  newline-normalized text.
- Fixed pytest argument review so `-k` and `-m` filter values are not mistaken for file paths.
  Collection overrides and unknown pytest options fail closed.
- Added complete pytest configuration previews and digest binding, including default root config
  files and explicit `-c` config files.
- Ensured a narrow explicit test target still reviews root-level and ancestor `conftest.py` files
  by inventorying the workspace root before test execution.
- Bounded and validated pytest test-source review size to prevent unbounded digest work.
- Added five new test groups for CRLF approval, pytest filter parsing, config review, root
  `conftest.py` review, and bounded descriptor reads.

### Quality and release engineering

- Added a release archive verifier that rejects path traversal, absolute paths, duplicate members,
  symbolic/hard links, cache directories, bytecode, build outputs, environment secrets, private
  keys, encrypted members, and oversized archives while checking required prompts and metadata.
- Added CI coverage enforcement (80% minimum), Ruff lint, strict Mypy, and verified wheel/source
  distribution builds on the CI host.
- Added `pytest-cov` and `build` to the development dependency extra.

### Verification

- 230 tests passing on the local Python 3.13.5 environment; measured package coverage is 81.72%.
- `pytest -W error`, coverage checks, compilation, wheel/source archive builds, and release archive
  verification executed locally; cross-platform matrix and Ruff/Mypy remain pending CI because the
  local environment cannot download those tools.

## 0.3.0 — 2026-12-07

### Implemented missing capabilities

- Added a bounded static Python AST repository map. It reports imports and symbol names without
  importing, evaluating, or executing repository modules.
- Implemented six built-in task templates and the `oikentic templates list` / `run --template` CLI.
- Implemented optional approval before every planned tool action. Denial, unavailable reviewers,
  callback errors, and oversized review previews fail closed.
- Improved project-memory retrieval to prefer task-relevant summaries; memory remains opt-in.
- Added strict project-memory JSON/schema validation and credential redaction on load.
- Added `oikentic init`, which creates a private starter configuration and refuses to overwrite.
- Added CLI version reporting and task-length limits.
- Hardened API response parsing against duplicate JSON keys, non-standard constants, malformed
  envelopes, malformed model IDs, and oversized model content.
- Added GitHub Actions coverage for supported Python and operating-system combinations.
- Removed the non-functional license-verification feature flag. No unsupported licensing capability
  is advertised; a genuine signature system requires an owner-managed signing-key lifecycle.

### Verification

- Test suite: 201 tests passing in the development container before final packaging.
- Ruff and Mypy could not be installed in the offline environment; their execution is not claimed.

## 0.2.2 — 2026-12-07

### Security and correctness

- Hardened Git commit inspection with `--no-renames`, preventing sensitive source paths such as `.env`
  from disappearing from the staged-path check after a rename.
- Refused staged regular files with multiple hard links before a Git commit.
- Rejected hard-linked files in workspace file operations and optional project-memory loading.
- Reworked text-file reads to use a bounded file descriptor, no-follow opening where supported,
  regular-file checks, and an enforced byte limit during the read.
- Made planner JSON parsing reject duplicate keys, `NaN`/`Infinity`, invalid response types, and
  responses larger than 32,000 characters.
- Made YAML configuration parsing reject duplicate keys at all mapping depths.
- Reduced sensitive data persisted in routine run logs: task, model rationale, finish summary, file
  contents, and patch bodies are represented by character counts and SHA-256 hashes.
- Added regression tests for the security and parsing cases above.

### Verification

- Automated test suite: 186 tests passing in the development container.
- Release packaging, extracted-archive tests, and wheel installation were verified separately.
