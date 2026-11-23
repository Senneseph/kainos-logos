"""The legal-doom codex as a Kainos module (M1 adapter, ADR-0029).

legal-doom keeps its stdlib-only purity and its own repo; this package
is the thin adapter that lets the *platform* talk to it through the
module contract — manifest, private board, declared capabilities,
named gaps. The adapter reads leddom from `LEGAL_DOOM_HOME` (a
checkout with a built store) and never re-implements any of the law:
every capability call goes through leddom's own `consult()` /
`contract_*` functions, so there is exactly one home for what the
codex says.

Trust class: the codex and the local store are TRUSTED local artifacts
(owner-built, versioned answers); contract documents are UNTRUSTED
input and land in the LOCAL docstore only — nothing in this module
ever leaves the machine (the legal-doom red line, preserved end to
end).
"""
