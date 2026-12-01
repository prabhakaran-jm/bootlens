# Static service mapping v1 (M2.5)

`map_services(InputSnapshot) -> MappingResult` validates the snapshot's contract
and parses its selected immutable bytes. It never reopens files or executes them.
The result contains immutable service coverage (sorted by service ID), record
coverage (original lexical-file and line order), selected source paths, and
stable diagnostics (code, service ID, source references, message). Source refs
use workspace-relative path and inclusive one-based line ranges. Missing launches
have no invented source location. The contract's service ID and declared launch
path appear in the message instead.

Exact path equality is the only launch mapping rule. Duplicate launch records
(including across files) are ambiguous, not collapsed. Missing/ambiguous
launches and unmatched in-scope launches block static acceptance, including
missing launches for declared optional services (conservative MVP choice).
Unknown/duplicate readiness annotations and unsupported records also block.

A known single barrier is a declaration, not an observation. Missing barriers,
barriers preceding their own unique launch, and `waitfor` are reported as
nonblocking **static** warnings; M3.7 must independently reject such inputs for
executable plans. No dependent ordering is inferred from text; M4.8 evaluates
observed runtime ordering. `waitfor` is never an IPC probe. Metadata and literal
non-script mappings are classified separately; out-of-scope mappings and all
unselected sources (including generated OS files) are not analysed or certified.
The static mapping result is not a release verdict and has no PASS status.

`unmatched_launches` preserves records for the M2.6 graph. `services` retains all
launch and barrier occurrences, including ambiguous ones; no guessed winner.
`records` preserves every parser record with its original provenance and explicit
classification. No graph edges, runtime observations, executable plan or CLI
integration are produced here. No new dependencies or schema code changes.
