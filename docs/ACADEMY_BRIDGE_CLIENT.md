# Academy orchestration port — review candidate

Orchestra remains the execution authority. The backend is the only durable
transaction store for these decisions. Stell AI remains the only intelligence,
Foundation checkpoint and independent assessment authority.

The existing scheduler must call the new `run_due` once per eligible tick.
The new module has no automatic startup, background thread, provider key,
model transport or direct database access. It must be composed with the
existing reviewed Foundation plan reader, single-evaluation executor and
authorized quota broker. These real bindings are not implemented by this
client and the default enabled flag is false.

Use the pinned internal backend TLS base URL ending in
`/api/v1/internal/academy` and dedicated service token from authorized
deployment secrets. No redirects, no original environment proxy, no HTTP
fallback, bounded request/response bodies and finite timeouts. Allowlist
the exact private service origin at deployment; never accept a user URL.
Verify network-level isolation, TLS trust, token redaction and the existing
release preflight before enabling. Use the existing quota broker to read
the raw signed receipt for the backend-minted nonce; only the backend
accepts/reserves it. A second fresh nonce and receipt are required before
the one reviewed evaluation. Recheck the original next checkpoint; a
changed plan or stop prevents any new call. Ambiguous reservation/begin/
evaluation outcome is never replayed automatically.

The backend source companion is the draft
[Stellcodex PR #180](https://github.com/stellcodex/stellcodex/pull/180).
Cross-source CI pins that exact reviewed Git commit and uses the actual
FastAPI bridge with disposable PostgreSQL, synthetic signatures and
one synthetic evaluator. Local tests use SQLite only for the isolated
fixture. No production database, provider or private training data.
This is not a release, a provider quota receipt, a successful live
Foundation evaluation or proof of learning. No deployment, scheduler,
or account/credential changes should follow solely from CI.
