# Vendored upstream refs

This tree was vendored (P0-3, NITRO-CKO-BACKLOG.md) to remove the build-time
network dependency on two cloned repositories. It replaces the `git clone`
steps previously in `goclaw/Dockerfile`.

| Repo | URL | Pinned ref | Vendored |
|---|---|---|---|
| goclaw | https://github.com/sausheong/goclaw.git | `c24c50ba2d16daff6aa2809b6c1a6f592977ae54` | 2026-08-03 |
| cortex | https://github.com/sausheong/cortex.git | `f9b57da83b5537e6a537fb707da34df0f79c1cea` | 2026-08-03 |

**Excluded on vendoring:** the top-level `goclaw-app` binary (a pre-built,
44MB macOS-app artifact tracked upstream) and `cortex/.git`, `goclaw/.git`.
The build target here is `./cmd/goclaw`, which does not depend on
`goclaw-app`; vendoring a binary blob unrelated to our build would bloat
this repository's history for no purpose. `cmd/goclaw-app/`'s *source*
(the wrapper's Go/Info.plist/icon files) is kept intact for fidelity.

`goclaw/`'s `go.mod` has `replace github.com/sausheong/cortex => ../cortex`;
`cortex/` must stay a sibling of `goclaw/` inside this `vendor/` directory
for that to resolve.

Patches `0001`–`0010` (originally applied at Docker build time from
`goclaw/patches/`) are applied on top of this vendored tree as individual
commits in this repository's history — see `git log --oneline -- goclaw/vendor/goclaw`.
`goclaw/patches/` is retained as a historical record and is no longer applied
at build time.
