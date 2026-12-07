# Oikentic Agent

**Local-first coding agent for Python 3.11+ and local Ollama models.** Apache-2.0.

Oikentic Agent follows `Plan → Act → Observe → Reflect → Repeat`. The model
chooses exactly one registered tool per cycle. Python code and shell commands are
never executed directly from model output; all actions pass through the tool
registry and safety checks.

## Implemented in this build

- OpenAI-compatible chat adapter for Ollama (`/v1/chat/completions` and `/v1/models`).
- Two-stage strict JSON planner: an initial 3-8 step `{steps: [...]}` plan, followed by one `{thought, action, arguments, done}` tool decision per cycle; duplicate keys, non-standard
  numeric constants, oversized responses, and malformed JSON are rejected; malformed JSON is retried once.
- YAML configuration parsing rejects duplicate keys instead of silently applying the last value.
- Agent loop with max-step guard, repeated-action guard, observation feedback, and final report.
- Repository map, bounded static Python AST index (names/imports only; no module execution), task-keyword file selection, approximate token budgeting, and bounded history compaction.
- Six standard task templates plus the Pro-only `add_tests` template for generating pytest tests from an existing Python module.
- Session memory; optional relevance-ranked project memory at `.oikentic/memory.json`, disabled by default.
- Optional human review before every planned tool action; when enabled, missing or denied review fails closed.
- Local JSONL logs at `.oikentic/logs/`, with basic secret redaction, hashed task/thought/final-summary
  metadata, and no outbound log transport. File contents and patch bodies are not copied into routine action logs.
- CLI commands: `init`, `run`, `chat`, `config show`, `doctor`, `templates list`, and `--version`.
- Ten MVP tools plus `finish`, each published with a JSON parameter schema.
- Path sandbox, command allowlist, explicit approval callbacks, timeouts, bounded process output,
  bounded file reads using no-follow file opening where supported, hard-link rejection for file tools and project memory,
  dry-run-first patching, and staged-only Git commits with sensitive-rename and staged-hard-link checks.

## Install

Python 3.11 or newer is required.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
python -m pip install -e ".[dev]"
```

Install and start Ollama separately, then download the model once:

```bash
ollama pull qwen2.5-coder:7b
```

The model weights are not included in this repository or Python package.

## Configure and run

Create a starter configuration in a new or existing working directory (the command never overwrites):

```bash
oikentic init
oikentic --version
oikentic doctor
```

The default `config.yaml` points to the local Ollama OpenAI-compatible endpoint:

```yaml
model: qwen2.5-coder:7b
base_url: http://localhost:11434/v1
temperature: 0.2
max_steps: 15
max_context_tokens: 8000
command_timeout: 60
workspace_root: .
log_dir: .oikentic/logs
allow_remote_base_url: false
pro: false  # gates Pro-only task templates; not a signed license entitlement
```

Environment variables override supported settings; see `.env.example`. The application does not
load a `.env` file automatically. Never commit API keys or credentials.

Optional controls are configured under `feature_flags` (or through environment variables):

```yaml
feature_flags:
  repo_map_ast: true
  task_templates: true
  multi_step_plan_review: true  # asks for y/yes before every selected tool action
  project_memory: false        # stores redacted task summaries locally
```

Equivalent environment overrides are `OIKENTIC_REPO_MAP_AST`, `OIKENTIC_TASK_TEMPLATES`,
`OIKENTIC_REVIEW_EVERY_STEP`, `OIKENTIC_PROJECT_MEMORY`, and `OIKENTIC_PRO`. The `pro`
setting defaults to `false`; the current setting is a local feature gate, not cryptographic license
verification. A future signed-license implementation is required before treating it as entitlement.

```bash
oikentic doctor
oikentic config show
oikentic run "Create hello.py that prints Hello, then run it"
oikentic run --template bugfix "Fix the crash in the parser"
# Set pro: true in config.yaml before using the Pro-only template.
oikentic run --template add_tests "Generate pytest tests for src/oikentic/config.py"
oikentic templates list --config config.yaml
oikentic chat
```

`run` and `chat` use the current directory as the workspace unless `workspace_root` or
`--workspace` is provided. The agent asks for confirmation before running project code, tests, package-manager operations,
unknown commands, or Git commits. Small direct Python/Node scripts are shown in full in the approval
prompt; scripts too large for a complete preview are refused. Pytest approval includes the discovered
test-file inventory and complete bounded `conftest.py` previews. External pytest plugin autoload is
disabled. Type `y` or `yes` to approve. Empty input, `n`, or any other answer denies the operation.

## Local-first and network behavior

**Local-first: with the default configuration, the model client communicates only with the local
Ollama-compatible `base_url`; it does not require a cloud service.** The HTTP clients disable
ambient proxy inheritance and do not follow redirects. `OIKENTIC_BASE_URL` overrides the configured
model endpoint; the application does not make telemetry or model-provider discovery calls elsewhere. Remote HTTPS endpoints are rejected unless
`allow_remote_base_url: true` is explicitly set.

To independently inspect traffic, run Wireshark while using the agent and inspect destination
addresses. No packet capture has been performed as part of this release.

This is not a complete network sandbox. Commands or project scripts that a human explicitly
approves (for example `pip install`, `npm test`, or Python/Node scripts) can themselves access the
network or read files available to the operating-system account. For a strict no-egress guarantee,
run the agent in an OS-level sandbox/container and enforce outbound firewall rules that permit only
the local Ollama endpoint. Do not rely on application-level allowlists as a substitute for OS
isolation.

## Security model

- All file-tool paths are resolved inside the workspace. Writes outside the workspace are denied,
  not merely approval-gated. Traversal, symlinks, hard-linked regular files, `.git`, `.oikentic`,
  `.ssh`, `/etc`, and common secret-file names are rejected or hidden from file tools. Reads use
  bounded descriptor-based I/O and reject a file that grows beyond its byte limit while being read.
- Commands use argument arrays with `shell=False`; shell chaining, redirection, and permanently
  blocked destructive patterns are rejected.
- Executables are resolved from trusted system paths rather than the caller's mutable `PATH`.
- The child environment strips Oikentic credentials, common cloud tokens, proxy variables, and
  interpreter injection variables.
- Unknown commands and code execution require explicit human approval by default; unrecognized
  approval-operation names fail closed.
- Project scripts are shown completely before approval within a strict preview limit. Pytest
  inventories the workspace test files, previews root/subdirectory `conftest.py` files and
  collection-affecting config files, binds approval to their exact file digests, disables external
  plugin autoload, and blocks explicit plugin loading and collection overrides. Unknown pytest
  options fail closed rather than silently weakening the review.
- Child-process output is drained incrementally and retained within a fixed cap; commands have a
  configurable timeout. POSIX process groups are terminated on timeout.
- `apply_patch` requires a dry-run of the exact patch against unchanged file content before apply.
- Git commits require pre-staged changes, expose the staged file list and complete bounded diff to
  the approval callback, refuse sensitive staged paths, and disable repository hooks/signing.
- Every run writes structured local JSONL events under `.oikentic/logs/`.

## Tests and quality checks

```bash
pytest -q
ruff check .
ruff format --check .
mypy src/oikentic
```

The automated suite includes safety, filesystem, Git, process, configuration, strict API JSON
parsing, AST non-execution, task templates, plan-review denial/approval, memory ranking, LLM transport
mocks, planner retry behavior, core-loop limits, JSONL logging, and a mocked end-to-end coding task.
GitHub Actions runs the test suite and builds a wheel on supported operating systems and Python versions.

## Known limitations

- Token budgeting is approximate (character-based), not based on the tokenizer of the selected model. Older action history is compacted deterministically; this is not a model-generated semantic summary.
- `.gitignore` interpretation is a safe, dependency-free subset, not a byte-for-byte implementation
  of Git's ignore engine.
- Unified diff support is limited to one UTF-8 text file; binary, rename, and complex Git patch
  extensions are not supported.
- Application-level path checks cannot eliminate all filesystem time-of-check/time-of-use races,
  especially when another process controlled by the same OS user can mutate the workspace concurrently.
- Windows child-process descendant termination is less comprehensive than POSIX process-group
  termination.
- Approved code and package-manager operations are inherently capable of executing arbitrary code;
  OS isolation is still required for hostile repositories.
- AST indexing is intentionally static and limited to bounded Python source files. It reports names
  and imports only; it does not resolve runtime symbols or execute modules.
- Task templates add instructions to the user task; they do not guarantee code quality or correctness.
- Per-step review is an interactive CLI confirmation, not a cryptographic authorization protocol.
- Project memory stores redacted task summaries locally. It is disabled by default and remains
  untrusted context; disable it for sensitive work or shared workspaces.
- No offline license-verification mechanism is included. A real Ed25519 licensing system requires
  an owner-controlled signing process and public verification key; no placeholder flag is exposed.
- Ruff and Mypy run as required CI quality gates, but were not executable in the offline local
  build environment used for this release. Their passing status is not claimed until CI completes.
- Pytest command options are deliberately restricted to a reviewed allowlist; unsupported options
  and collection overrides are rejected rather than guessed at.
