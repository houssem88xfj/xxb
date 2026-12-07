# Security and Threat Model

## Assets

Source code, uncommitted changes, credentials, local model configuration, Git metadata, and the
host user's files/processes.

## Threats

The model may produce malformed or adversarial tool requests. Repositories may contain prompt
injection, symlinks, malicious test code, package hooks, and files that resemble credentials. An
approved build/test/package command may execute arbitrary repository code.

## Controls

- Workspace path resolution rejects traversal and resolved escapes. File tools additionally reject
  symlink paths, hard-linked regular files, `.git`, `.oikentic`, `.ssh`, and common secret-file names.
  Reads open a descriptor with no-follow semantics where supported and enforce the byte limit while
  consuming the file, not only with an earlier file-size check.
- Shell execution uses argv and `shell=False`; shell operators and selected destructive commands are
  blocked. Executables are pinned to trusted system locations.
- Child environment variables containing common credentials, proxy settings, and runtime injection
  settings are removed.
- Unknown commands, project code, tests, package operations, and Git commits require a human
  approval callback by default. Unknown approval-operation names fail closed.
- Small direct Python/Node scripts are displayed completely before approval. Pytest approval shows
  discovered test names and bounded complete `conftest.py` contents. External plugin autoload and
  explicit pytest plugin loading are disabled.
- Local metadata/log directories are private on POSIX; log creation uses exclusive file creation.
- Process output is bounded; commands have a timeout. POSIX child process groups are killed on
  timeout.
- Git reads disable external diff/text conversion helpers. Commits are limited to pre-staged files;
  sensitive paths are checked with rename detection disabled so a renamed `.env` is still blocked;
  staged hard links are rejected, and hooks/signing are disabled.
- Planner and HTTP API JSON reject duplicate object keys and non-standard numeric constants;
  response bodies and planner content are size-bounded. YAML configuration rejects duplicate keys
  at every mapping depth.
- The optional static Python AST index parses files without executing imports or module-level code,
  and is capped by file count, source bytes, and symbol count.
- Per-step plan review is opt-in; a missing reviewer, oversized preview, exception, or non-exact
  approval denies the action before tool dispatch.
- Routine JSONL events hash task text, model rationale, final summaries, source content, and patch bodies
  rather than storing those values verbatim.
- Optional project-memory loading rejects symlinks, non-regular files, hard-linked files, duplicate
  JSON keys, unsupported schema versions, and invalid record fields; persisted text is redacted.
- The LLM client contacts only its configured endpoint, defaults to loopback Ollama, disables proxy
  inheritance, and does not follow redirects. Remote HTTPS is an explicit opt-in.

## Residual risks

Task templates only change task framing and never grant additional tool permissions. The `pro`
boolean is currently a user-editable local feature gate, not a license or security boundary; do not
use it as proof of entitlement until signed offline license verification is implemented. The AST index
is static; it does not import or execute workspace code. Project-memory content remains untrusted and
may contain prompt-injection text despite structural validation and redaction.

This application-level policy is not a kernel sandbox. Approved Python/Node/test/package commands
can access the filesystem and network with the host account's permissions. Environment filtering
reduces credential exposure but cannot prevent scripts from reading other files or opening sockets.
Filesystem checks cannot eliminate every race with a hostile process. Windows process-tree cleanup
is less comprehensive than POSIX. Use a restricted OS account/container and egress firewall for
untrusted repositories or strict offline operation.

## Reporting

Do not include credentials, private keys, or sensitive project data in bug reports. Reproduce issues
inside a disposable workspace whenever possible.
