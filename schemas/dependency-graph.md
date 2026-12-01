# Declared dependency graph v1 (M2.6)

`build_graph(InputSnapshot) -> GraphResult` consumes the validated contract and
M2.5 mapping over the same immutable snapshot. It never reopens or executes
input files. Graph nodes are declared services (`origin=declared`) and each
unmatched launch occurrence (`origin=source`, no invented service identity).
Unmatched IDs include the source path and line, so repeated launches stay
separate. All dependency edges point from prerequisite to consumer and have
`origin=declared`. They come only from explicit contract `requires` entries.
Each node/edge preserves available inclusive source ranges; absent launches
have no fabricated location. The original mapping and diagnostics remain
available. The output is deterministic and `to_dict()` is JSON-compatible.

`topology(prerequisites, source_refs=None)` is the internal bounded declared
service graph helper. Lexicographic Kahn ordering covers declared services
only, not unmatched source launches. A missing prerequisite blocks ordering
of its consumer and descendants; a cycle blocks its members and descendants.
The residual set is sorted; a stable DFS returns one concrete closed directed
cycle witness if a cycle exists. No residual node is appended to the order.
Unknown prerequisites and cycles produce blocking catalog diagnostics with
available source references. Normal inputs already reject these invalid
contracts in M2.2, before startup analysis; the helper independently verifies
this logic. A theoretical declaration order is not an execution schedule or
proof of coverage. Missing or ambiguous mapped launches retain the original
blocking diagnostics; an unresolved launch for a required prerequisite also
produces `INVALID_DEPENDENCY` referencing the consumer and prerequisite.

Static `declared_order` per edge is `barrier_before_consumer`,
`barrier_after_consumer`, or `unknown`. It compares unique source positions in
the selected lexical-file sequence, requiring the prerequisite's own launch
before its annotation. Missing/ambiguous launch or prerequisite barrier, or
premature prerequisite barrier, yields `unknown`. A late annotation is a
static finding, not evidence that a runtime violation occurred, and does not
block the controlled early-launch experiment. This does not silently reorder
or repair the source. M3.7 must validate executable plans independently and
M4.8 must derive `DEPENDENCY_ORDER_VIOLATION` only from actual event evidence.

`evidence_kind=static_only`, `observed_state=unknown`, and
`observed_order=unknown` explicitly distinguish declarations from observations.
No runtime verdict or release PASS is produced. Unselected files are outside
scope. No new dependencies, schema changes, CLI wiring or native code.
