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

## Coordinated typed v2 local Foundation port
This candidate depends on the exact reviewed backend typed v2 commit and
Stell AI Foundation #16 (c70d5ce9f406805c0b76556e39140ed34dc8ed10);
the CI checkout pins both. It imports the Foundation checkpoint implementation
from an explicitly installed reviewed source package. No runtime dynamic fetch
or second scheduler. Production packaging/deployment and exclusive ownership
must be reviewed; no import on default application startup has been added.

The shared plans now bind a kind (foundation-local-smoke or qwen-provider).
Qwen is specialist only, requires independent Foundation admission and
positive real usage. Local Foundation requires exactly zero provider tokens
(the local-only contract, not a measurement of an actual service). Both
paths must satisfy the same two fresh signed free-quota checks, 10-minute
spacing and existing conservative reserve/budget caps. No fallback/retry.

FoundationPort is an opt-in composition for the existing Orchestra scheduler
tick. It uses the real original checkpoint core, pins original session/model/
exam version, the backend local_authorize action for the two pre-call checks,
and an independent backend local_ack lookup after staging/finish. On a
subsequent enabled tick, a staged local result is reconciled before new work:
a matching durable backend ack is required before atomic SQLite advancement,
and that tick never issues another model call. Pending attempted/unknown,
missing checkpoint, wrong model digest, absent/mismatched ack, or uncertain
uncommitted finish are blocked. There is no remote replay, artificial token
count or certification. A separately authorized reconciliation invocation is
only a local commit of prior proven evidence, even after stop; it is not
training activation. Synthetic test candidates and signed fixtures are not a
production model, provider or owner authorization. No production schema,
source packaging, signer, quota broker, local model identity or TLS is supplied
by this candidate.
