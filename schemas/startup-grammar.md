# Startup grammar v1 (M2.4)

`parse_startup(FileSnapshot)` returns an immutable tuple of `StartupRecord`;
`parse_snapshot(InputSnapshot)` flattens selected sources in snapshot order.
Records carry workspace-relative file, inclusive one-based line range, kind,
path, literal argument tuple (excluding executable/path), background flag,
explicit barrier service ID and optional diagnostic code/message. Unsupported
records are blocking; later mapping and CLI must never discard them. No
records imply readiness or dependency edges. Blank/comment/shebang and
script_begin/script_end records are metadata. `waitfor` retains an optional
seconds token as a string and is only a path check. `out_of_scope` labels
non-script file mappings, not certified safe operations.

Supported subset: plain `.sh` fragments, or one `[+script] .script = {`
block in `.build` (horizontal whitespace around `=`; at least one space after
attribute). Closing brace must stand alone. Only simple literal `target=source`
mappings outside the block, optionally prefixed by `[perms=0755]` (3–4 octal
digits), are labelled out of scope. Other outer syntax, include directives,
nested/repeated/missing/unterminated blocks are blocking. This is deliberately
narrower than a full QNX buildfile grammar. Only listed first-line shell
shebangs are recognised; shebang is metadata. Absolute paths use ASCII letters,
digits, `_`, `.`, `-` and slash-separated nonempty components, excluding `.` and
`..`. Arguments use ASCII letters/digits and `_.:/=-`; optional final `&`
marks a background launch. Blank lines and full-line comments are recognised.
Exact `# bootlens:ready ID` barriers are BootLens-only annotations. Malformed
reserved annotations are blocking. LF and CRLF are supported; bare CR is not.
No expansion, quoting, inline comments, shell syntax, or input execution.
The examples are alternative synthetic parser inputs, not to be selected together.
They do not constitute complete bootable images. The `.build` syntax and actual
source-to-supervisor mapping require native mkifs/QNX verification in M4.
No mapping, graph, plan generation or CLI connection occurs in this module.
