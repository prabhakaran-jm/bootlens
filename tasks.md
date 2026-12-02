# BootLens — Development Task Breakdown

- Version: 0.2.0 (approved; progress updated)
- Date: 2026-12-01
- Milestone: M4.12
- Requirements: `requirements.md` v0.2.0, SHA-256 `9229ca374cc57047889517b4789593cc93b234e4752fa9d602fce199f3862b6a`
- Design: `design.md` v0.2.0, SHA-256 `8d84ac72eeb36a1d5104366561ec2cf1b4e4df36384ee286eb706d865c4cef69`
- Target: licensed QNX SDP 8.0 x86-64, QEMU 8.2.2/KVM, Ubuntu 24.04 WSL2
- Status: Foundation, static analysis, native readiness and serial-first execution complete; baseline qualification and release verification pending.

## 1. Execution rules

- Prior feasibility records are local-only and are not production acceptance tests.
- P0 tasks are mandatory. P1 is optional and must not delay P0. P2 is deferred. Publication clearance is mandatory for submission, not a prerequisite to private development.
- Work on one numbered leaf task at a time or independent tasks with satisfied dependencies. Mark complete only when its acceptance checks have been run and the result recorded. A skipped native test is NOT a native pass. A test can pass by correctly observing a readiness FAIL.
- Use source-only commits on short-lived feature branches after the initial foundation commit; review diffs and run relevant tests before merging to `main`. Do not claim branch protection exists unless configured.
- Keep SDK, generated images, generated SDK source/config, credentials, raw logs and restricted derived evaluation records outside Git, including private Git. Work root defaults to `~/bootlens-local/`; do not change or overwrite `~/qnx-spike` M0 evidence. Keep actual run records local until permission is clarified.
- No arbitrary shell evaluation of startup/contract text; no automatic edits to production startup; no cloud or LLM dependency. No whole-system/safety/real-time claims.
- Record test commands, outcomes and remaining limitations locally; public documentation must pass the publication review. Checkpoints below are exit criteria, not calendar promises.

## 2. M1 — Project foundation

- [x] M1.1 — Private repository created (`prabhakaran-jm/bootlens`).
- [x] M1.2 — Native Linux workspace created (`~/projects/bootlens`).
- [x] M1.3 — Development environment verified (Python 3.12.3, Git 2.43.0, Node 24.23.0, npm 11.21.3, QNX SDK tools).
- [x] M1.4 — GitHub HTTPS authentication and clone verified; local author identity and unborn `main` configured. Credential file restricted to mode 600; credentials remain unencrypted.
- [x] M1.5 — Local feasibility records preserved; details remain outside Git.
- [x] M1.6 — Requirements draft copied; revised version pending approval.
- [x] M1.7 — Design draft copied; revised version pending approval at M1.8.
- [x] M1.8 [P0] — Review the requirements, design and this task plan together; record approval, traceability, open decisions and any amended hashes. **Depends:** M1.6, M1.7. **Accept:** source hashes match; all P0 criteria have tasks; resolve blocking specification contradictions before coding; distinguish M0 facts from proposed features.
- [x] M1.9 [P0] — Scaffold repository and host tests. **Depends:** M1.8. **Deliver:** design §2.1 directories, `pyproject.toml`, pinned validated PyYAML/pytest dependencies, source package, CLI skeleton, original smoke fixtures, `.gitignore`, README and initial TESTING.md. **Accept:** isolated venv install, import/CLI smoke test and pytest succeed without SDK; ignore checks cover private outputs, keys, images and caches; no real logs or proprietary artifacts staged.
- [x] M1.10 [P0] — Initial reviewed source-only commit and push to `main`. **Depends:** M1.9. **Accept:** inspect staged paths/diff, commit with configured identity, push and verify remote branch and clean local tree. No automatic public visibility changes.
- [x] M1.11 [P0] — Foundation checkpoint. **Depends:** M1.10. **Accept:** clean checkout can install and run host smoke tests; spec versions and scope recorded; private work root separated. NFR-01, NFR-04, NFR-05, NFR-06.

## 3. M2 — Contracts, conservative parser and dependency graph

- [x] M2.1 [P0] — Freeze versioned contract, native event and run schemas, reason/diagnostic codes and shared protocol fixtures before producer/consumer implementation. **Depends:** M1.11. **Accept:** valid example contract, exact scalar types, explicit required fields, stable diagnostic sort; document runtime rules not expressible in JSON Schema; exact event fields/reasons and summary/cleanup in design §7.1.1; reject require_baseline false; shared golden positive/negative JSON fixtures and schema review. (AC-01.1–01.3)
- [x] M2.2 [P0] — Strict JSON/restricted YAML loader and bounded validation. **Depends:** M2.1. **Accept:** reject duplicates, aliases, anchors, tags, unknown fields, invalid UTF-8/NUL, nonfinite numbers, invalid IDs/endpoints/launches, unsupported probes, invalid int/deadline bounds, unknown dependencies, invalid prerequisite closure and excessive size/depth; no host execution. (AC-01.1–01.4; NFR-03)
- [x] M2.3 [P0] — Workspace path validation, immutable input snapshots and canonical digests. **Depends:** M2.1. **Accept:** reject path escapes, escaping symlinks, nonregular/oversize files and unsupported types; digest sorted normalized path/hash manifest and canonical contract; changes detectable; input never executed. (AC-01.3–01.4; NFR-03, NFR-08)
- [x] M2.4 [P0] — Implement grammar v1 for selected buildfile script blocks and plain startup fragments. **Depends:** M2.3. **Accept:** launch paths, literal argv, background flags, waitfor, reserved BootLens barrier annotations, comments, line provenance; unsupported constructs reported, not evaluated; validate controlled script syntax against installed mkifs during M4. (AC-02.1–02.3)
- [x] M2.5 [P0] — Bind launch records to explicit contracts and classify coverage. **Depends:** M2.2, M2.4. **Accept:** missing/duplicate/ambiguous mappings and unknown in-scope statements block acceptance; out-of-scope sources labelled; waitfor not readiness; no inferred edges from sequential text. (AC-02.2–02.4; AC-03.4)
- [x] M2.6 [P0] — Construct deterministic graph and diagnostics. **Depends:** M2.5. **Accept:** prerequisite-to-consumer edges, unmatched launch nodes, Kahn ordering, stable DFS cycle witness, unresolved required dependencies and source references; no invented order for cyclic nodes. (AC-03.1–03.2, AC-03.4)
- [x] M2.7 [P0] — Implement `analyse` CLI with JSON and static-only verdicts. **Depends:** M2.6. **Accept:** correct fixtures, blocking static diagnostics, unknown coverage, stable ordering; machine-readable stdout only with JSON, human diagnostics stderr; never label static success a release PASS. (AC-02.1–02.4; AC-03.1–03.2, AC-03.4; AC-09.5)
- [x] M2.8 [P0] — Static analysis checkpoint. **Depends:** M2.7. **Accept:** all M2 host tests pass in clean environment; original valid/invalid fixtures, negative security and deterministic-output tests; R-01/R-02 and static R-03 criteria traced. Runtime AC-03.3 remains open until M4.

## 4. M3 — Independent native QNX services and bounded probes

- [x] M3.1 [P0] — Spike independent `name_attach`/`name_open` in licensed local guest. **Depends:** M1.11. **Accept:** independently started service discovered by probe without parent PID/chid; verify capabilities, pulses and documented absence errors on installed target. Resolve T1 or revise scope/design before proceeding; no production security changes.
- [x] M3.2 [P0] — Implement explicit 16-byte protocol v1 codec in `native/protocol.h` and associated source/tests. **Depends:** M2.1. **Accept:** fixed-width little-endian fields, message type above `_IO_MAX`, request bounds, nonce/version/type/trailer validation, known byte vectors and strict compilation; malformed protocol yields ERROR. (AC-04.5, AC-04.7)
- [x] M3.3 [P0] — Implement independent `bl-config` and `bl-worker` fixture services. **Depends:** M3.1, M3.2. **Accept:** healthy, broken, delayed, missing-registration modes; receive union fits pulse/request; distinguish pulse/system/application messages, validate exact request length and clean name detachment; unexpected failures distinct from contract failures. (AC-04.1–04.5)
- [x] M3.4 [P0] — Implement `bl-probe` with monotonic discovery and IPC deadlines. **Depends:** M3.1, M3.2. **Accept:** bounded retry/backoff for confirmed absence, check TimerTimeout immediately before MsgSend, validate response and reason, close connection on every path; status 0/1/2; no claim retry loop alone bounds blocked name_open. (AC-04.1–04.7)
- [x] M3.5 [P0] — Native build system and protocol/service test harness. **Depends:** M3.3, M3.4. **Accept:** qcc x86-64 with `-Wall -Wextra -Werror`; outputs outside Git; controlled local integration harness runs and validates exit status, expected/actual, reason, timeout and cleanup, not merely exit status.
- [x] M3.6 [P0] — Build supervisor child ownership and deadline management. **Depends:** M3.5. **Accept:** bounded child result transport; discovery stall, crash, invalid result and expired supervisor deadline become ERROR; owned TERM/KILL/reap with cleanup reserve, no global process kills. (AC-04.5–04.7; NFR-02)
- [x] M3.7 [P0] — Implement allowlisted startup plan and readiness barriers. **Depends:** M2.6, M3.6. **Accept:** exact source-to-plan mapping per design §5.4, declared operation order preserved, reject unmapped waitfor or missing barrier in executable plans, only supported executables/modes, block consumer on observed failed prerequisite, explicit early-launch test fixture, no fake launches, no silent reorder. Validate budget includes cleanup. (AC-03.3; AC-05.2–05.3)
- [x] M3.8 [P0] — Implement single-writer guest event protocol and startup supervisor. **Depends:** M3.7, M2.1. **Accept:** run-bound monotonic sequence, strict fields, child stdout cannot inject events, terminal event after cleanup, structured reason/expected/actual, supervisor summaries; match frozen schema and shared fixtures, including run_error, cleanup and exact field rules; controlled output tests. (AC-05.3–05.4; AC-07.1, AC-07.3–07.4)
- [x] M3.9 [P0] — Native readiness checkpoint. **Depends:** M3.8. **Accept:** actual QNX healthy/wrong response/missing registration/timeout cases; SEND and REPLY timeout paths, invalid protocol, discovery stall and cleanup tests; separate test expectations from service verdict. M0 results not counted as these tests. (AC-04.1–04.7)

## 5. M4 — Serial-first QNX execution and evidence

- [x] M4.1 [P0] — Implement preflight and private work-root ownership. **Depends:** M1.11. **Accept:** discover SDK, qcc, mkifs, mkqnximage, dumpifs, QEMU, KVM permissions and actual initialisation, architecture/tool metadata; no automatic bridge/sudo changes; unique UUID directory, no overwrite, path validation, restrictive permissions. (AC-06.1–06.2, AC-06.6; NFR-03–04)
- [x] M4.2 [P0] — Prototype direct serial-only QEMU with existing known-good image in disposable copy. **Depends:** M4.1. **Accept:** verify actual disk format and argv, boot with `-nic none`, serial stdout separate from diagnostics; bounded stop; if needed isolated user-mode NIC with no forwards and fixed recorded settings; no guest SSH requirement. Resolve T2 before scaling. (AC-06.3–06.6)
- [x] M4.3 [P0] — Build manifest, variant mapping and immutable run plan. **Depends:** M2.8, M3.7, M4.1. **Accept:** registered variants map to exact selected source; bind contract/config/plan and input hashes, run ID, environment; do not embed final IFS digest within itself; comparable A/B/C settings and same contract. (AC-05.3, AC-06.2, AC-07.1, AC-07.4)
- [x] M4.4 [P0] — Implement image builder and startup snippet materialisation. **Depends:** M3.8, M4.3. **Accept:** fresh per-run build; compiled guest binaries and plan included in IFS; foreground post-start supervisor; verify actual generated script and IFS using dumpifs; exact installed mkqnximage options tested; original controlled source-to-plan mapping recorded; no generated-file edits. (AC-05.1–05.3, AC-05.5)
- [x] M4.5 [P0] — Implement artifact hashes and disposable disk copies. **Depends:** M4.4. **Accept:** record IFS/base disk and initial copy hashes, verify before launch, copy equality, no baseline overwrite; reject mismatch; unique writable disk state. (AC-06.2, AC-07.4)
- [x] M4.6 [P0] — Implement bounded process runner for builds and QEMU. **Depends:** M4.2. **Accept:** argv only, new owned session, concurrent stream drain, monotonic deadlines, log/line bounds, startup/launch/exit status, bounded TERM/KILL/reap in finally; fake processes exercise timeout, interrupt, launch failure, early exit, flood and TERM refusal. (AC-06.3–06.4; NFR-02)
- [x] M4.7 [P0] — Implement strict serial parser against frozen event/run schemas. **Depends:** M2.1, M3.8. **Accept:** exact `BOOTLENS/1 ` prefix, UTF-8 and length checks, strict JSON duplicate keys, required types/fields, event kinds, consecutive seq, matching run and manifest, exactly one terminal, reject later structured records. Original synthetic fixtures clearly labelled. (AC-07.1–07.5)
- [x] M4.8 [P0] — Implement service-state and runtime ordering validation. **Depends:** M4.7, M2.6. **Accept:** exact required service coverage; launch/channel/readiness/blocked rules; wrong response/timeout/missing discovery consistency; justified blocked dependent; early consumer launch reported; impossible transitions ERROR; summary and cleanup consistency; one independent Startup complete after terminal. (AC-03.3–03.4, AC-05.3–05.4, AC-07.3)
- [x] M4.9 [P0] — Implement evidence envelope and revalidation. **Depends:** M4.5, M4.8. **Accept:** atomic versioned run record, raw log and artifact hashes, parser/runner/manifest identity, provenance, deterministic diagnostics; rehash and reparse on use; synthetic imports cannot claim actual provenance; stale/mixed/missing/changed records rejected; hashes not attestation. (AC-07.1–07.5)
- [x] M4.10 [P0] — Integrate `preflight` and `run` CLI. **Depends:** M4.4–M4.6, M4.9. **Accept:** isolated fresh build/launch/capture/stop path, real runner provenance, required terminal and boot completion before finalising, no interactive guest step, own-contract verdict distinct from release. Record intentional VM stop; no unverified graceful OS shutdown claim. (AC-05.1, AC-06.1–06.6, AC-09.5)
- [x] M4.11 [P0] — Actual startup vertical slice A/B/C. **Depends:** M4.10, M3.9. **Accept:** independently build and boot healthy baseline, faulty wrong response with channel found and justified blocked worker, corrected configuration with fresh run and both healthy; actual logs and image identities local. Confirm post-start behaviour (T3) and event framing (T4); no editing existing evidence. These are own-contract outcomes until M5 gate. (AC-05.1–05.5)
- [x] M4.12 [P0] — Native edge-case and runner checkpoint. **Depends:** M4.11. **Accept:** actual delayed/missing/early-launch variants; assert reason, event order and no orphan owned VM; tests for absent/duplicate completion, corruption, interruption and stale/mixed evidence; document unsupported paths; resolve T2–T5 or record explicit blocking error. (AC-03.3, AC-04.3–04.6, AC-05.4, AC-06.1–06.6, AC-07.1–07.5)

## 6. M5 — Baseline comparison and authoritative release gate

- [ ] M5.1 [P0] — Baseline qualification and compatibility policy. **Depends:** M4.9, M4.12. **Accept:** explicit qualify command with QUALIFIED/0, NOT_QUALIFIED/1 and ERROR/2; mandatory distinct baseline; actual healthy evidence, known compatible scenario/contract/schema/arch/fixture/VM/SDK settings; distinct run IDs; missing/invalid/unknown required compatibility blocks; config/image digest may differ. (AC-08.3–08.5)
- [ ] M5.2 [P0] — Implement comparator and runtime overlay. **Depends:** M5.1, M4.8. **Accept:** per-service PASS-to-FAIL regression, ordering violation, source reference and evidence seq; A/B/C identities preserved, fresh correction distinguished, candidate failure not excused by baseline. (AC-03.3, AC-08.1–08.4)
- [ ] M5.3 [P0] — Implement pure deterministic gate and gate schema. **Depends:** M5.2. **Accept:** ERROR/2 precedence over incomplete observed failure; complete actual failure FAIL/1; valid satisfied contracts and baseline PASS/0; reject synthetic/missing/incompatible evidence; stable reason ordering and explicit coverage. (AC-09.1–09.4, AC-09.6)
- [ ] M5.4 [P0] — Integrate `compare`, `qualify` and `gate` CLI. **Depends:** M5.3. **Accept:** gate revalidates retained artifacts/logs, output single JSON object with required fields, atomic verdict persistence, valid JSON on invalid CLI input when requested, stderr human diagnostics, exit status equals verdict. (AC-07.5, AC-08.1–08.5, AC-09.1–09.6)
- [ ] M5.5 [P0] — Host CI and aggregate test runner. **Depends:** M5.4. **Accept:** pinned host tests on Linux with no SDK; opt-in actual native suite separately labelled; aggregate nonzero for any expectation mismatch (status/reason/response), no unguarded tee; no actual evidence artifact upload by default. (AC-09.5; NFR-01, NFR-06)
- [ ] M5.6 [P0] — End-to-end release gate checkpoint. **Depends:** M5.5, M4.12. **Accept:** actual A qualifies, B vs A FAIL/1, C vs A PASS/0; D/E/F expected failures under compatible settings; invalid evidence G ERROR/2; repeat same inputs yields identical substantive decision; missing/invalid baseline, malformed records, changed hashes and unexpected runner failures block. All P0 functional criteria have local acceptance evidence or explicit blocker.

## 7. M6 — Optional offline reporting

- [ ] M6.1 [P1] — Implement offline read-only HTML report from authoritative gate JSON. **Depends:** M5.6. **Accept:** deterministic graph layout, actual vs synthetic/unknown labels, baseline/candidate outcomes, expected/actual/reason, links to source diagnostics, gate matches JSON; HTML escaping, no remote assets/write endpoints/arbitrary commands. (AC-10.1–10.4; NFR-09)
- [ ] M6.2 [P1] — Rule-based evidence-linked explanations. **Depends:** M6.1. **Accept:** missing dependency/wrong response/timeout suggestions labelled unverified; no automatic modifications; verified correction only via fresh run. (AC-11.1–11.3)
- [ ] M6.3 [P1] — Reporting checkpoint. **Depends:** M6.2. **Accept:** render actual local A/B/C report, malicious strings escaped, offline and read-only; all P1 claims backed by evidence; otherwise defer M6 and keep CLI demo.

## 8. M7 — Reproducibility, licence clearance and submission

- [ ] M7.1 [P0] — Request written licence/publication and competition eligibility clarification. **Depends:** none; begin immediately in parallel with M1/M2. **Accept:** record applicable terms and written answer covering functional evaluation evidence, video, derived reports and any distribution; distinguish permitted source from restricted artifacts. Unanswered or unclear remains a submission blocker, not a local development blocker. (NFR-04; T6)
- [ ] M7.2 [P0] — Fresh checkout and supported-environment validation. **Depends:** M5.6. **Accept:** documented setup, pinned host dependencies, fresh local SDK-based actual demo and cleanup, exact verified platform/tools, no paid services; record skipped/unverified cases explicitly. (NFR-01–02, NFR-06–07)
- [ ] M7.3 [P0] — Final documentation and judge workflow. **Depends:** M5.6, M7.2. **Deliver:** README, TESTING, JUDGING, DEMO with commands, scope, evidence semantics, expected A/B/C outcomes, troubleshooting, licence prerequisites, no safety claims. **Accept:** judge uses own permitted SDK; reproduction steps independently followed; no fabricated proof. M6 not required; include only implemented optional features. (NFR-01, NFR-05, NFR-10; NFR-09 where possible)
- [ ] M7.4 [P0] — Repository and publication security audit. **Depends:** M7.1, M7.3. **Accept:** inspect tracked files/history, credentials, proprietary/derived artifacts, notices and permissions; review planned video, screenshots, reports and submission text against written permission; keep private if unresolved. (NFR-03–04)
- [ ] M7.5 [P0] — Final acceptance and controlled demo preparation. **Depends:** M7.2, M7.3, M7.4. **Accept:** P0 traceability complete; actual A/B/C proof and gate exit codes verified, demo accurate, no unverified features claimed. If M6 implemented include only verified report. Publication of restricted content requires clearance.
- [ ] M7.6 [P0] — Submission readiness checkpoint. **Depends:** M7.5. **Accept:** verify current official hackathon rules/deadline and required fields, eligibility and licence permissions; review final assets, judge access and links. Submit only permitted artifacts with user approval; do not change repo visibility automatically. A failed permission/eligibility gate means no restricted publication.

## 9. Deferred P2

- [ ] P2.1 — Optional timing diagnostics (R-12). **Depends:** M5.6 and applicable permission. **Accept:** documented clock/scope/conditions/limitations; no hardware boot guarantee or worst-case real-time claim; permission review before publishing. Not part of MVP. (AC-12.1–12.3)
- Broader grammar, production service adapters, software acceleration, richer web dashboard and other extensions require separate scope/design approval. No claim they are implemented.

## 10. Acceptance traceability

Ranges below refer to the exact criteria in `requirements.md`; completion requires individual acceptance checks, not merely marking the row complete.

| Criteria | Planned verification tasks |
|---|---|
| AC-01.1–01.3 | M2.1, M2.2, M2.3, M2.8 |
| AC-01.4 | M2.2, M2.3 |
| AC-02.1–02.4 | M2.4, M2.5, M2.7, M2.8 |
| AC-03.1–03.2 | M2.6, M2.8 |
| AC-03.3 | M3.7, M4.8, M4.12, M5.2 |
| AC-03.4 | M2.5, M2.6, M4.8 |
| AC-04.1–04.4 | M3.3, M3.4, M3.9, M4.12 |
| AC-04.5–04.7 | M3.2, M3.4–M3.6, M3.9, M4.12 |
| AC-05.1–05.5 | M3.7–M3.8, M4.4, M4.8, M4.10–M4.12 |
| AC-06.1–06.6 | M4.1–M4.2, M4.5–M4.6, M4.10, M4.12 |
| AC-07.1–07.5 | M4.3, M4.7–M4.9, M4.12, M5.4 |
| AC-08.1–08.5 | M5.1–M5.2, M5.4, M5.6 |
| AC-09.1–09.6 | M5.3–M5.6 |
| AC-10.1–10.4 | M6.1, M6.3 (optional) |
| AC-11.1–11.3 | M6.2, M6.3 (optional) |
| AC-12.1–12.3 | P2.1 (deferred) |
| NFR-01 | M1.9, M1.11, M5.5, M7.2–M7.3 |
| NFR-02 | M3.6, M3.9, M4.6, M4.12, M7.2 |
| NFR-03 | M2.2–M2.3, M4.1, M4.6, M7.4 |
| NFR-04 | M1.9–M1.11, M4.1, M7.1, M7.4 |
| NFR-05 | M1.9, M1.11, M2.1, M7.3 |
| NFR-06 | M1.9, M3.9, M5.5, M7.2 |
| NFR-07 | M4.10, M7.2 |
| NFR-08 | M2.3, M2.6, M4.9, M5.3, M5.6 |
| NFR-09 | M2.7, M5.4, M6.1, M7.3 |
| NFR-10 | M2.5, M5.3, M7.3–M7.5 |

## 11. Expected acceptance matrix (not completed test results)

| Run | Evidence | Native observation | Expected decision |
|---|---|---|---|
| A | Actual QNX | config and worker pass in declared order | QUALIFIED / 0 (not release approval) |
| B | Actual QNX | config channel found, 41 instead of 42; worker blocked | FAIL / 1 against A |
| C | Actual QNX | independent corrected rebuild, both pass | PASS / 0 against A |
| D | Actual QNX | channel found, IPC timeout | FAIL / 1 |
| E | Actual QNX | process launched, no name registration before deadline | FAIL / 1 |
| F | Actual QNX | consumer launches before prerequisite readiness PASS | FAIL / 1 |
| G | Synthetic negative host fixture | invalid/missing/conflicting/mixed event or artifact | ERROR / 2 |

D/E/F comparison requires compatible policy/settings; otherwise ERROR for incompatibility. Synthetic fixtures test host logic but never qualify a release. A is not a release acceptance against itself.

## 12. Scheduling and decision gates

Suggested planning windows (not guaranteed completion dates): 1–2 Dec foundation/static core; 2–5 Dec independent IPC and serial spike in parallel where possible; 5–9 Dec actual A/B/C boot vertical slice; 9–11 Dec release gate and host CI; 12–13 Dec fresh reproduction, documentation and permitted demo assets; reserve remaining time for fixes and submission after confirming the official deadline. These overlap only for independent work; dependencies above take precedence. M6 optional only after P0 gate passes with time remaining. No timing diagnostics for MVP. If behind schedule, cut visual report and extras, not evidence validation, timeouts, licence review or actual A/B/C tests.

| Decision | Owner action |
|---|---|
| T1 independent discovery and pulse/timeout semantics | M3.1, M3.9: verify native behaviour; revise spec if needed |
| T2 serial-only boot | M4.2: no NIC first, isolated user-mode fallback |
| T3 post-start failure completion | M4.11: verify actual marker semantics; no silent acceptance relaxation |
| T4 strict event transport | M4.7–M4.12: reject corrupt stream, single writer |
| T5 grammar / actual fixture mapping | M2.4–M2.8, M4.4: validate narrow subset |
| T6 publication and eligibility | M7.1, M7.4, M7.6: written clarification and submission gate |

### Review resolutions (M1.8)

- REV-01/06: explicit `qualify` CLI and separate baseline qualification terminology.
- REV-02: freeze event schema and shared fixtures at M2.1 before native implementation; parser follows the frozen schema.
- REV-03: require a distinct compatible qualified baseline; reject false baseline policy.
- REV-04: source-ordered allowlisted plan with explicit BootLens readiness annotations and operation provenance; no hidden barriers or reorder.
- REV-05: retain actual feasibility observations and logs in the local record only; publication clearance remains open.
- Native named IPC, real post-start completion, exact installed mkifs grammar and serial-only boot still require the listed spikes. Pin validated dependencies; no mandatory frontend packages.
- M1.8 approval recorded by the developer at the M2 checkpoint.

## 13. Completion log convention

For each task, record ID, date, source commit (when available), exact test command, test expectation and observed verdict, evidence kind, local evidence location, remaining issues and reviewer decision. Keep actual evaluation values and restricted artifacts local. The tracked task status should not include restricted details; review publication permission before making even functional evaluation claims public. Use the checklist as a development record, not a claim of certification.
