# Oikentic Agent 0.4.2 — Release verification

Verification date: 2026-12-07

## Enhancement included

- Added the Pro-gated `add_tests` task template. It instructs the agent to discover the target
  when necessary, read the target module and related tests before editing, generate deterministic
  offline pytest tests only, avoid modifying production code, and run tests after generation.
- Added `AgentConfig.pro: bool = False`, configurable via YAML and `OIKENTIC_PRO`. Invalid
  non-boolean values are rejected. CLI template listing hides Pro-only templates unless enabled;
  selecting the template while Pro is disabled is rejected.
- Updated `oikentic init`, `config.yaml`, `.env.example`, README, and SECURITY documentation.

Important: `pro` is currently a local, user-editable feature gate only. It is not a signed license
check or a security boundary. The Ed25519 offline entitlement work is not part of this release.

## Tests

- Baseline before the change: `python -m pytest -q` — 263 passed.
- After the change: `python -m pytest -q -W error` — 269 passed.
- Coverage: `python -m pytest -q -W error --cov=oikentic --cov-fail-under=80` — 269 passed,
  81.98% total coverage.
- `python -m compileall -q src tests` — passed.

The bare `pytest -q` executable did not collect `scripts.verify_release` in this environment because
its import path differed; the canonical `python -m pytest` invocation passed both before and after
the change.

## Scope and limitations

Only enhancement 1 (`add_tests`) was implemented. `repo_map`, project `memory` changes, and
Ed25519 `license_key` are intentionally deferred to separate iterations. The local `pro` toggle
can be edited by the workspace owner and must not be treated as paid entitlement until the signed
license verification feature is implemented.
