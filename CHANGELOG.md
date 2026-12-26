# Changelog

## v0.4.12 — 2026-12-26

- **Default Headroom Threshold (`config.py`, `helptext.py`)**:
  - Lowered default `rotation.min_quota_headroom` from `5.0` to `2.0` (2%) so accounts are used closer to their 5-hour limit before fresh turns proactively rotate to a backup account.
  - Updated `README.md`, `QUICKSTART.md`, `docs/cheatsheet.md`, `docs/architecture.md`, and regenerated `docs/cli-guide.md`.

## v0.4.11 — 2026-12-26

- **Early-Reset Quota Pause Recheck (`proxy.py`)**:
  - Added `RotationProxy.recheck_paused_quota(tried)` so that when every unblocked account fails a non-`/models` request and at least one returned `quota`, the proxy re-checks live usage (throttled per account by `QUOTA_RECHECK_DELAY`) for any untried account holding a future `quota:` pause.
  - If an account reset early or had a credit redeemed externally (`eligible` and `usage_allowed is True`), the stale pause is cleared (`quota-pause-cleared reason=early-reset`) and the request immediately retries on that account instead of returning a premature `429`. Still-limited accounts update their reset timestamp; `auth:`/`profile:` pauses and unconfirmed checks are left untouched.
- **Tests & Docs**:
  - Added `EarlyResetRecheckTest` in [tests/test_validation_and_help.py](tests/test_validation_and_help.py); **237 isolated tests pass**.
  - Updated `README.md`, `docs/architecture.md`, `docs/projects-and-threads.md`, and regenerated `docs/cli-guide.md`.

## v0.4.10 — 2026-12-24

- **Clearer Auth & Login Recovery UX (`state.py`, `accounts.py`, `cli.py`, `helptext.py`)**:
  - `state.unblock(name)` now clears stale cached `quota.status == "auth invalid"` entries (while preserving normal `ready`/`limited` quota snapshots), so a freshly re-authenticated account is immediately eligible for `GET /models` and new turns instead of waiting for cache expiry.
  - Added post-login `_finish_login(profile)` helper called by both `profile add` renewal and `profile reauth` to unblock the account, run a live `quota.fetch(timeout=10)`, and print immediate readiness or quota status.
  - `mycodex profile add <existing>` now delegates to `profile reauth <existing>` (preserving `_same_account()` protection), and `mycodex --profile <NAME> login [--browser]` routes to `profile reauth <NAME>` while bare `mycodex login` and all `logout` commands stay blocked.
  - Device-code login failures (`code not in (0, 130)` without `--browser`) now suggest retrying with `--browser` on desktops.
- **Auth-Invalid Backup Visibility (`proxy.py`, `remote_cmd.py`)**:
  - Added `_annotate_auth_hint()` in `proxy.py`; when `Handler._send_failure()` returns a JSON `quota` failure while another pool account failed auth or holds an active `auth:` block, it logs `auth_failed=...` and appends a concise `mycodex profile reauth <NAME>` hint to `error.message` / `detail` (preserving HTTP status, `resets_at`, and leaving non-JSON/SSE responses untouched).
  - Updated `mycodex remote status` `Rotation pool` output to surface `sign in again: <name> (mycodex profile reauth <name>)` both when no account is ready and when another account is serving.
- **Tests & Docs**:
  - Added `LoginAndAuthUxTest` in [tests/test_validation_and_help.py](tests/test_validation_and_help.py); **235 isolated tests pass**.
  - Updated `README.md`, `QUICKSTART.md`, `docs/cli-guide.md`, `docs/architecture.md`, `docs/cheatsheet.md`, and `docs/projects-and-threads.md`.

## v0.4.9 — 2026-12-13

- **Codex CLI `0.177.4` Alignment & Upgrade Safeguards (`__init__.py`, `codex.py`, `launch.py`, `doctor.py`, `auto_resume.py`)**:
  - Updated `TESTED_CODEX_SERIES = "0.177."` with `COMPATIBLE_CODEX_SERIES = ("0.169.", "0.177.")` and `MIN_GPT63_ASTRA_VERSION = (0, 177, 1)` so `mycodex` works cleanly before and after upgrading `codex` from `0.169.0` to `0.177.4`.
  - Added `0.177.4` CLI value flags (`--env`, `--startup-client-info`, `-o`, `--output-last-message`, `--output-schema`, `--thread-source`, `--cyber-access-program`, plus `app-server` `--ws-*` flags) to `launch._VALUE_FLAGS`.
  - Added `codex.installed_version()` (honoring `MYCODEX_CODEX_BIN` and non-standalone binaries), numeric SQLite filename ordering in `codex._connect()` (`state_10.sqlite` > `state_5.sqlite`), bundle-aware `sandbox_status()`, and tuple-based `version.json` update checks in `doctor.py`.
  - Recorded `codex_version` and `mycodex_version` in `state/remote-serve.json` so `mycodex remote start`, `status`, and `remote doctor` detect running-vs-installed binary skew across upgrades.
- **GPT-6.3-Astra Remote-to-Mobile Relay Listing & Proxy Hardening (`proxy.py`, `model_cache.py`, `remote.py`, `remote_cmd.py`, `config.py`, `cli.py`, `helptext.py`)**:
  - Added `Verdict("model")` in `proxy.classify()` so `model_not_found` / `model_not_in_accessible_catalog` rotates cleanly across eligible accounts without placing a 30-minute false `quota` pause on healthy accounts; tightened text heuristics and isolated `GET /models` from mutating `proxy.current` / `switches`.
  - Decoupled `GET /models` from prompt quota pauses in `Handler._proxy()` (keeping `models_source` / paid profiles eligible for `/models` even while quota-paused), expanded `_is_paid_plan()` for all `0.177.4` paid `PlanType` values (`ent26`, `hc_consumption`, `law`, `finserv`, etc.) with `quota.cached`/`stored` priority, and fixed `RotationProxy.plan()` demotion of newly fetched `auth invalid` or weekly-limited primaries.
  - Added opt-in floor `remote.client_version_override` (`--client-version <X.Y.Z|default>` on `remote start` / `remote-control`, rotating mode only) for legacy `0.169.0` hosts before CLI upgrade, automatically ignored once the installed CLI reaches `>=` the override.
  - Added `Model catalogue` reporting to `remote status` and `remote doctor`, and eliminated the `_learn_reset` vs `auto_redeem` quota-cache race (`quota.fetch(..., save=False)`).
- **Test Isolation & Audit Hardening (`config.py`, `accounts.py`, `auto_resume.py`, `tests/`)**:
  - Resolved `paths.CONFIG_FILE` dynamically in `config.py` and expanded `Sandbox` in `tests/test_core.py` to isolate all `mycodex.paths` locations (preventing direct `unittest` runs from writing `config.json` or `systemd/mycodex-remote.service`).
  - Acquired `auth._locked()` on `profile_add` / `profile_reauth` writes, added `http.client.HTTPException` handling in `quota.py` / `model_cache.py`, and refunded unhandled `auto_resume.execute_due()` attempts on mid-batch `AppServerClosedError`.
  - Added [tests/test_codex_0177_and_astra.py](tests/test_codex_0177_and_astra.py); **229 isolated tests pass**.

## v0.4.8 — 2026-11-28

- **Automatic Mobile Refresh on Project Create & Seed (`projects.py`, `remote_cmd.py`, `cli.py`)**:
  - `mycodex projects add` (when registering a new project) and `mycodex remote seed` / `mycodex seed` (when the first turn completes) now restart an active `mycodex-remote.service` automatically so paired phones see new projects without manual restarts (`--no-restart` opts out; `--no-wait` or unresolved/interrupted turns skip restart to protect the active turn; seed-only flags passed with a thread ID fail fast).
- **New `mycodex remote doctor [--json]` Command (`remote_cmd.py`, `codex.py`, `doctor.py`, `cli.py`, `helptext.py`)**:
  - Diagnoses the phone service, relay account quota, rotation proxy/pool, `remoteControl` connection, paired clients, registered project roots, mobile `thread/list` visibility & `thread/loaded/list` hydration, hidden non-`openai` threads, `bwrap`/sandbox readiness, workspace trust (`config.toml`), `.codex-global-state.json` presence, and recent SQLite + `proxy.log` errors (scoped to the last hour).
- **Sandbox, Approval & Workspace Trust Controls (`codex.py`, `config.py`, `remote.py`, `remote_cmd.py`, `doctor.py`)**:
  - Added `codex.sandbox_status()` (`bwrap` PATH/bundled detection, kernel/AppArmor userns sysctls, recent `%bubblewrap%` errors) surfaced across `doctor`, `remote doctor`, `remote status`, `remote start`, and `remote seed`.
  - Added `--sandbox` (`read-only`, `workspace-write`, `danger-full-access`, plus `default` on `remote start`) and `--approval` (`untrusted`, `on-request`, `never`, plus `default` on `remote start`) to `remote start`, `remote-control`, and `remote seed`, plus locked/atomic `--trust` (`[projects."..."] trust_level = "trusted"`) in `~/.codex/config.toml`.
- **Tests & Documentation Alignment**:
  - Added [tests/test_remote_enhancements.py](tests/test_remote_enhancements.py); **208 isolated tests pass**.
  - Updated `README.md`, `QUICKSTART.md`, `helptext.py`, `docs/cli-guide.md`, and `docs/*.md`, removing stale links to removed docs (`project-review.md`, `redeployment.md`).

## v0.4.7 — 2026-11-27

- **Audit Follow-Ups & Edge-Case Hardening**:
  - **Proxy Body Guard (`proxy.py`)**: Added truncated chunked-EOF and truncated `Content-Length` validation in `_read_body()`, returning HTTP `400` (`bad_request`) instead of forwarding truncated bodies.
  - **Auto-Resume & Turn Attribution (`auto_resume.py`)**: Truncated `_current_turn_span()` at the next `task_started`/`turn_started` when inspecting an older `turn_id`, and refunded retry `attempts` on connection-level failures while tracking handled threads once per sweep.
  - **Code & Documentation Consolidation**: Removed trivial internal aliases (`remote_cmd.ACTIVE`, `accounts._names`), consolidated `docs/mycodex-audit-report.md`, and removed superseded `docs/` audit/deployment files (`project-review.md`, `workflow-audit.md`, `redeployment.md`, `mobile-relay-visibility-audit.md`).
- **Tests**: **197 isolated tests pass**.

## v0.4.6 — 2026-11-26

- **Codex CLI 0.169.x Alignment & Reliability Hardening (`TESTED_CODEX_SERIES = "0.169."`)**:
  - **Model Cache & Sync (`model_cache.py`)**: `fetch_and_write()` / `_fetch_envelope()` now write full 5-field `ModelsCacheEntry` envelopes, derive `client_version` from `codex.version()`, send `ChatGPT-Account-Id` with `401` token refresh retry, validate RFC3339 `fetched_at` + `etag` + `client_version`, preserve target `identity`, and refuse to clobber a valid relay cache with an invalid/envelope-less source.
  - **Shared State & Locks (`state.py`, `auth.py`, `profiles.py`)**: Serialized `state.load()` reads/publication under `_cache_lock` with `stat()` signature validation (`_state_sig`) and `copy.deepcopy()` isolation; `auth._locked()` acquires `<CODEX_HOME>/auth.lock`; `profiles.prepare_home()` shares `.sqlite-maintenance.lock`, `.tmp/plugins.sync.lock`, and `session_index.jsonl.lock`, and unlinks mismatched `-wal`/`-shm` symlinks for private SQLite DBs.
  - **Auto-Resume & Redemption (`auto_resume.py`, `redemption.py`, `remote.py`)**: Aligned `classify()` and `_current_turn_span()` with `codex 0.169.0` events (`usageLimitExceeded`, `usage_limit_exceeded`, `rateLimitExceeded`, `task_started`, `turn_aborted`) and sub-second `ts_nanos` log scoping; atomically claimed due retries under `state.editing()` enforcing `max_retries_per_turn`; rotated global `tick()` batches; caught `SystemExit` in `remote.py`; cleared `reset_attempt` before post-consume `account/rateLimits/read` in `redemption.consume()`.
  - **App-Server, Proxy, Launcher & Maintenance (`appserver.py`, `proxy.py`, `launch.py`, `procs.py`, `maintenance.py`, `codex.py`, `threads.py`, `accounts.py`, `remote_cmd.py`)**: Replaced deprecated `includeTurns=True` with `thread/turns/list` pagination (`read_thread_with_turns`) and `"excludeTurns": True` on `thread/fork`; added masked WebSocket Pong (`0x8A`) and disconnect propagation; updated `launch.wants_proxy()` for `0.169.0` commands/flags (keeping `agents` proxied) and `procs.classify()` exact basename matching; matched curly-apostrophe quota phrases (`You\u2019ve`), excluded cached `auth invalid` profiles from `/models`, enforced 64 MiB `MAX_REQUEST_BODY`, and locked `RotationProxy.pool()`; added literal `PROFILES_ROOT` matching in `maintenance.audit()`, SQLite warning logs + `find_threads()` literal prefix lookup in `codex.py`, and pre-stop confirmation + `systemctl` failure propagation in `accounts.profile_remove()` / `remote_cmd.stop()`.
- **Test Suite & Documentation**: Consolidated audit regressions into `tests/test_codex_0169_audit.py` (**195 isolated tests pass**); refreshed `README.md`, `QUICKSTART.md`, `helptext.py`, and `docs/*.md`.

## v0.4.5 — 2026-11-25

- **Opt-In Auto-Resume Engine (`auto_resume.py`)**: Added thread halt diagnosis,
  classification (`quota_5h`, `approval`, `other`), and quota-window auto-resume
  (disabled by default: `auto_resume.enabled = false`, `threads = []`).
  - Only turns blocked by 5-hour quota exhaustion (`quota_5h`, including cascading
    Free-profile `model_not_found` fallback when all Plus profiles in rotation are
    5h-limited) are eligible when explicitly opted in globally or per-thread.
  - Approval blocks (`waitingOnApproval`) and unrelated failures are never auto-retried.
  - Persists idempotent schedule/resume tracking per `(thread_id, turn_id)` in
    `state/accounts.json`, waits until `reset_at + buffer_seconds`, re-verifies live
    quota at wake-up with configurable backoff, clears stale proxy quota pauses for
    confirmed ready profiles, and dispatches `"Try again"` cleanly via `thread/resume`
    + `turn/start` inside `mycodex-remote.service`.
- **Thread-Targeted `feed` Command (`remote_cmd.py`, `cli.py`)**: Extended `mycodex feed`
  and `mycodex remote feed` to detect UUID/thread-prefix targets and resume/feed existing
  threads via `thread/resume` + `turn/start` (supporting both `--message` and positional
  text with `--no-wait`), while preserving `seed` behavior for directory targets.
- **New `mycodex auto-resume` CLI Group**: Added `status`, `check`, `enable`,
  `disable` (which immediately cancels pending jobs), and `run`.
- **Test Suite & Documentation**: Added isolated unit tests in `tests/test_auto_resume.py`;
  all **178 tests pass**. Updated `docs/cli-guide.md` and `docs/cheatsheet.md`.

## v0.4.4 — 2026-11-22

- **Mobile Relay Thread Visibility (`threadSource: "user"`)**: Fixed seeded project conversations
  being invisible in the ChatGPT mobile app (`codex_chatgpt_android_remote`). The app derives
  project groupings client-side from `thread/list` filtered by `thread_source == "user"`. Seeding
  now explicitly passes `"threadSource": "user"` to the official daemon's `thread/start` RPC so
  new project conversations appear immediately under "Projects" and "Recent Projects" on the phone.
- **Built-in `feed` Command Alias**: Added `mycodex feed` and `mycodex remote feed` as top-level
  and remote command aliases for `mycodex remote seed`, providing direct message dispatch into
  project conversations while strictly respecting YAGNI principles.
- **Mobile Relay Forensic Diagnostic Record (`docs/mobile-relay-visibility-audit.md`)**: Included
  the comprehensive forensic audit detailing the mobile client's discovery protocol, timeline
  analysis, Bubblewrap loopback constraints on Linux/EC2 unprivileged namespaces, and verification.
- **Unit Test Coverage**: Added tests in `test_improvements.py` asserting `threadSource: "user"`
  propagation on thread start and `feed` CLI routing. The test suite now passes **169 isolated
  application tests**.

## v0.4.3 — 2026-11-17

- **Decoupled Model Catalogue Proxy Routing**: Model list requests (`GET /backend-api/codex/models`)
  are decoupled from turn/prompt quota pauses. The proxy continuously routes model queries
  through the configured Plus source (`models_source` or highest-tier member), ensuring
  connected mobile and terminal sessions retain access to the full model catalogue (including
  Astra and Sol) even when accounts temporarily reach their 5-hour rolling turn limits.
- **Live Backend Catalogue Sync (`model_cache.py`)**: Added `fetch_and_write` to retrieve
  the model list directly from the OpenAI backend using the Plus account's credentials on demand
  and during `mycodex remote models share`, eliminating errors when a source profile lacks a
  pre-existing local cache.
- **Plan-Tier Ranking & Model Error Failover (`proxy.py`)**: Profile ranking now prioritizes
  Plus accounts over Free accounts for turn execution. Added `MODEL_CODES` (`model_not_found`,
  `unsupported_model`, etc.) to HTTP 400 error classification so that backend model-unsupported
  rejections automatically rotate to an eligible account rather than failing the turn.
- **GPT-6.2 Model Family Integration**: Verified and integrated OpenAI's newly launched **GPT-6.2
  model family** (`gpt-6.2-sol`, `gpt-6.2-astra`), verified priority 1 and 2 in the live catalogue,
  and confirmed active serving to ChatGPT mobile clients and local CLI commands.
- **Test Suite Race Condition Hardening**: Resolved a multi-threaded timing race in
  `test_completed_response_releases_turn_affinity_but_keeps_token_origin` using bounded
  completion polling. **167 isolated application tests** pass.
- Successfully verified on host with connected remote relay, zero-downtime service restart,
  and active pairing preserved.

## v0.4.2 — 2026-10-12

- Automatic reset-credit redemption now requires confirmed **0% weekly quota and
  at least one available credit**. A normal exhausted 5-hour window never qualifies,
  including after a backend rejection. The existing setting remains opt-in.
- Fresh requests check weekly-paused accounts in configured priority order and stop
  at a usable account. Each needed reset consumes one credit and saves the updated
  balance; unavailable accounts fall back to the next candidate. A live check under
  the redemption lock prevents spending after weekly quota or credit availability changes.
- A successful weekly reset keeps its prompt on the recovered account even below
  the five-hour headroom threshold. Updated command help and usage documentation.
- The approved host deployment completed at **2026-10-12 08:42:13 UTC**, enabling
  weekly-only automatic redemption after stopping the old proxy. Its two-minute
  health monitor finished with no misses or rollback attempts. Fresh checks confirm
  the connected relay/proxy, retained phone identity/pairing and project threads,
  and preserved independent Codex processes (v0.4.2 deployment record).
- **166 isolated application tests** pass. The frozen recovery version passed 145
  tests; 30 private observer checks cover lifecycle and policy activation/recovery.
  Real credits were not spent for verification. Automatic spending remains off by
  default in new installations; this host's approved setting is on.
- Release publication updates version metadata and documentation. It does not
  restart the already deployed relay or change its loaded weekly-only behavior.

## v0.4.1 — 2026-10-08

- Clarified that relay cache sharing preserves user model defaults and saved thread
  choices. Account rotation forwards each thread's requested model and reasoning settings
  unchanged. Two additional isolated regressions verify these guarantees; 145 tests pass.
  This patch updates version metadata, help wording, tests, and documentation while preserving the
  v0.4.0 application behavior.
- The earlier waiting deployment job was cancelled before restarting. The replacement
  handoff includes independent recovery and final deployment verification before
  documentation, commit/tag push, and GitHub publication are completed automatically.

<!-- mycodex-deployment-status:start -->
The v0.4.1 host deployment completed at **2026-10-08 03:19:26 UTC**, with `outcome: deployed`
and 0 rollback attempts. The independent observer finished its
two-minute health monitor. Fresh checks confirmed the connected relay, control
socket and proxy, retained phone identity/pairing and conversation projects, and
preserved independent Codex processes. The service uses the verified v0.4.1
working-tree launcher; 145 isolated application tests pass. User model choices
remain unchanged. Private observer/recovery artifacts are excluded from Git.
<!-- mycodex-deployment-status:end -->

## v0.4.0 — 2026-10-08

### Quota recovery and relay models

- Quota-paused accounts are checked again at the next fresh model-request boundary
  when their persisted 5-hour/weekly reset time or pause deadline is due. Explicit
  readiness restores configured account priority; unknown or still-limited results
  retain the pause, including when a fresh request carries a completed turn-state header.
  Overlapping responses sharing a token retain affinity until the last response finishes;
  completed tokens preserve issuer history. Fresh unbound requests follow explicit order,
  or remaining quota with session/current affinity breaking ties when no order is set.
- `mycodex remote models share [SOURCE]` copies a selected Plus model catalogue to the
  configured phone relay without restarting it or changing pairing. The saved source is
  refreshed before later managed relay starts; an optional-cache failure warns and leaves
  the existing relay cache and phone service startup intact.
- Cache copying validates UTF-8 JSON, rejects symbolic-link sources and unsafe
  destinations, and replaces only `models_cache.json` atomically with private file
  permissions. Login, installation identity, and other account data are preserved.
  Malformed or deeply nested JSON produces a readable failure rather than a traceback.
  Non-regular sources, including FIFOs, are rejected without blocking optional startup.

### Upgrade behavior and validation

- At v0.4.0 publication, new CLI invocations loaded 0.4.0 while the running proxy
  awaited a guarded restart. That waiting job was later cancelled before restarting
  and superseded by the v0.4.1 handoff.
- The package contains 29 modules; 143 isolated tests pass with external HTTP, external
  subprocess launches, and service signals blocked. Generated help and public documentation
  links are checked.
- Existing R01/R06 service lifecycle defects and other historical limitations remain noted below (R01 was later resolved; see [docs/mycodex-audit-report.md](docs/mycodex-audit-report.md)). Real reset spending, phone
  rendering, and full concurrency/recovery behavior are not established by these tests.

## v0.3.0 — 2026-10-05

This release adds project management, existing-conversation linking, earned-reset
redemption, proactive usage routing, and complete plain-language command help.

### New commands

- `mycodex projects [list]`: registered folders and non-archived conversation counts.
- `mycodex projects add DIR [--name NAME]`: register a folder without a model turn.
- `mycodex projects clean PROJECT [--dry-run] [--yes]`: archive verified empty or
  untouched built-in ready checks; preserve real work and active conversations.
- `mycodex threads link ID [--project PROJECT]`: assign an existing conversation and
  load it through `thread/resume`, without a model turn or service restart.
- `mycodex quota redeem [NAME]`: deliberately spend an earned reset with a durable
  retry key and account-specific official app-server checks.
- `mycodex rotation headroom [PERCENT]`: configure the fresh-request 5-hour usage
  threshold, initially 5%; sticky requests retain their account.
- `mycodex rotation auto-redeem on|off`: automatic earned-reset spending is opt-in,
  off by default, and restricted to qualifying exhausted 5-hour windows.
- `mycodex use NAME` and a full conversation UUID are shortcuts for selecting an
  account and resuming a conversation.

### Fixes and usability

- Empty usage replies or missing permission never report readiness. HTTP and reset
  RPC snapshots require explicit usage permission; stated limits take precedence.
- Failed checks invalidate stale ready cache. Legacy snapshots without recorded
  permission need a fresh check. Invalid numeric values and data shapes are rejected.
- Damaged login/settings/state and malformed server replies receive readable errors.
  Malformed refresh replies leave saved login untouched. Unreadable durable account
  history is preserved, including pending reset keys and adoption mappings.
- Global `--profile NAME` selects quota checks; explicit names and `--all` take
  precedence. Global `--dry-run` reaches cleanup/migration and is rejected by other
  management commands instead of being ignored.
- Foreground phone mode rejects unsupported service options. Watch intervals and
  conversation/log counts require positive values; headroom accepts 0–100.
- Every mycodex subcommand has detailed help without required positional values.
  The [command guide](docs/cli-guide.md) shares the terminal descriptions. Existing
  command/flag names and JSON status codes remain compatible.
- `doctor --fix` and `--fix-rollout-paths` repair verified legacy rollout references
  with a SQLite backup. Ambiguous, busy, or orphaned references are reported rather
  than purged. Ordinary inspection remains read-only.
- RPC completion matching checks both conversation and turn and preserves unrelated
  notifications. Failed client initialization closes its relay child.

### Upgrade behavior and validation

- New phone-service starts enable relay failover by default. `--no-failover` keeps
  the phone account fixed; `remote restart` preserves the saved choice. A relay account
  switch can require phone sign-in/pairing with the replacement account.
- Preserve `state/accounts.json`: it contains durable retry identity, not only cache.
  Strict validation may expose damaged files that older versions silently accepted.
- Online usage/diagnostic checks may renew logins and save snapshots. Model requests,
  cleanup, and credit spending have the side effects described in detailed help.
- Updating source does not reload already-running processes. The host deployment
  completed on 2026-10-05 with a corrected independent observer and retained pairing;
  its temporary private observer scripts are not a reusable CLI feature in this release.
- 114 isolated project tests pass. The temporary deployment observer had 22 mocked
  regressions; these are separate host artifacts, not part of the public test suite.
  No real reset credit was consumed for release validation.

### Known open issues

- R01: forced removal of the active relay can stop the phone connection before the
  removal confirmation; cancellation does not undo that stop.
- R06: an immediate Codex child exit bypasses the periodic relay failover tick.
- Startup legacy relocation, thread lookup/listing ceilings, numeric SQLite schema
  selection, WebSocket Ping replies, and broader concurrency/recovery risks were
  tracked in the v0.3.0 review and resolved in [docs/mycodex-audit-report.md](docs/mycodex-audit-report.md). Do not treat the deployment
  observer as a permanent fix for R01/R06.

## v0.2.0 — 2026-10-03

First public release: persistent accounts, shared Codex state, reactive request rotation,
systemd phone relay, quota/diagnostics, project seeding, and migration from prodex.
See the [GitHub release](https://github.com/manojvermamv/mycodex/releases/tag/v0.2.0).
