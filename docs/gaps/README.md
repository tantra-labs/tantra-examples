# Gap Index — `tantra-examples`

Per workspace rule `.agents/rules/gap-tracking.md`:

- **Gaps** (`docs/gaps/XXXX-*.md`): individual missing features / stubs / mirrors /
  hardcoded stand-ins.
- **Plans** (`docs/plans/XXXX-*.md`): collections of gaps.
- Numbering is per-repo, sequential, never reused.

Dismantled from the former `docs/roadmap/` directory: completed milestones now live in
[`docs/design/implementation-record.md`](../design/implementation-record.md) and the
file mapping in [`docs/design/code-migration-map.md`](../design/code-migration-map.md);
the remaining work is enumerated below.

Every gap names the owning repo so that when the owning surface ships, closing the gap
here means deleting the mirrored code and re-pointing consumers.

## Open Gaps

| # | Title | Severity | Status | Plan |
| :--- | :--- | :--- | :--- | :--- |
| [0013](0013-retire-harness-manifest-and-loader-mirrors.md) | Retire remaining `harness/{manifest,config,loader}.py` mirrors | low | open (2026-12-26) | root [0027](../../../docs/plans/0027-backlog-burn-down.md) §4 |
| [0015](0015-migrate-examples-to-typed-v2-client-and-cover-broker-workflows.md) | Examples use untyped `Client` dicts, legacy ID shims, and lack tutorials for smart/multi-leg orders, margin checks, Black-76 chains, and ACP | medium | open (2026-12-30) | [0007](../plans/0007-canonical-v2-sdk-tutorials-across-api-categories.md) (root `0037`) |

## Closed Gaps

Closed and merged gaps are not listed here. Their records (closing commits, follow-ups) live in git history: `git log -p -- docs/gaps/README.md`. Numbers used so far, never reused: 0001, 0002, 0003, 0004, 0005, 0006, 0007, 0008, 0009, 0010, 0011, 0012, 0014.
