# Static analysis CLI v1 (M2.7)

`bootlens analyse --workspace . --contract examples/contracts/startup.json --startup examples/startup/healthy.sh --json`

`--workspace` defaults to the current directory. Repeat `--startup` for multiple selected files; lexical relative-path order is the declared input order, not an inferred execution schedule. Select one of the alternative healthy examples, not both. Analysis uses immutable input snapshots and never executes input text or opens an SDK/VM. `--json` emits exactly one object to stdout; diagnostics go to stderr. Human output states static scope and limitations.

| static_status | Exit | Meaning |
| --- | --- | --- |
| OK | 0 | No blocking static finding or warning in selected scope |
| WARN | 0 | Nonblocking static findings (including late barriers); not executable-plan approval |
| FAIL | 1 | Blocking static findings or a definite dependency cycle |
| ERROR | 2 | Invalid arguments, malformed/unreadable inputs or internal error |

Invalid dependency references rejected by contract validation are input errors (2). The cycle exception is a definite static violation (1), consistent with design section 8. Error reports have null graph, coverage and input manifest rather than fabricated partial results. Upstream contract errors identify services in the message; no invented startup locations. Reports always identify `evidence_kind=static_only`, `release_authorised=false`, `runtime_verified=false`. The graph includes declared edges, unknown observed states and source references. Coverage includes selected records, classifications and declared services, and identifies unselected sources as unanalysed. Manifest hashes bind exact selected bytes and canonical contract, not built images. No runtime evidence or gate verdict is produced. WARN is not permission to execute a plan; later plan validation must reject unsupported operations. Other CLI commands remain fail-closed scaffold commands.

Reports may include local source paths and literal arguments; keep private inputs and reports outside Git. The CLI is not a shell parser, sandbox, complete system analysis, or release authority.
