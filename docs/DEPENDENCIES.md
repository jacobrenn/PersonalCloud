# Dependency & Image Pinning

This repository is a Docker-Compose-only stack. It contains **no application
source code and no package manifests** (`package.json`, `requirements.txt`,
`pyproject.toml`, `Cargo.toml`, etc.), so there is nothing to lock with
`package-lock.json` / `poetry.lock` / hashed `requirements.txt`. The dependency
surface is the container images referenced in `docker-compose.yml`; those are
pinned there and inventoried below.

## Image inventory (as of 2026-12-08)

| Service | Image reference in compose | Status |
| :--- | :--- | :--- |
| gitea | `docker.gitea.com/gitea:latest` | ⚠️ **Not pinned** — registry unreachable from build host (egress proxy returned 403); see "Open items" |
| gitea_db | `docker.io/library/postgres:17.12` | Tag pinned (latest 17.x, 2026-12). **Digest not verified** — Docker Hub unreachable |
| rustfs | `ghcr.io/rustfs/rustfs:1.0.7@sha256:69bd3c4d8d79b74723bfd68c9fbd9085155d4d4b44a5a136d87502f3075cc68c` | ✅ Tag + multi-arch index digest pinned (verified via GitHub Packages) |
| rustfs-init | `docker.io/library/alpine:3.25.0` | Tag pinned (current stable, docker-library/official-images). **Digest not verified** — Docker Hub unreachable |
| searxng | `ghcr.io/searxng/searxng:2026.12.6-410179429@sha256:649ac027b32c7175cd21f7dfb52d2aac208a4366d8fdb5df9861320b8c377581` | ✅ Tag + multi-arch index digest pinned (verified via GitHub Packages) |
| litellm | `ghcr.io/berriai/litellm:v1.112.3@sha256:316c6ca078b508527a05db43293262aef49b13b1e018259c7628bfc9f5c25799` | ✅ Tag + multi-arch index digest pinned (`v1.112.3` == what `latest`/`main-stable` resolve to; GitHub package version 1718381924) |
| litellm_db | `docker.io/library/postgres:17.12` | Same pin as `gitea_db` |
| devpi | `jonasal/devpi-server:latest` | ⚠️ **Not pinned** — registry unreachable from build host; see "Open items" |

Notes on the digests above:

- ghcr.io digests were captured from the GitHub Packages UI pages for each
  package version (the index/manifest digest, i.e. the value printed next to the
  version tag, used with `image: name:tag@sha256:...`). This is the same value
  `docker buildx imagetools inspect <ref>` prints as the index digest.
- Per-arch child manifest digests (recorded for reference, not used in compose):
  - rustfs 1.0.7: amd64 `5af1a1a6…` / arm64 `86cf17b5…` (index above)
  - searxng 2026.12.6-410179429: amd64 `a7060bfb…` / arm64 `ece17023…` / arm/v7 `e624e491…` (index above)
  - litellm v1.112.3: amd64 `12eab6ae…` / arm64 `5e5d8ec9…` (index above)
  - litellm `main-latest` (mutable, same version 1718381924 at time of writing):
    index `316c6ca0…` — identical, confirming v1.112.3 == main-latest == latest at capture time.
- Docker Hub tags (`postgres`, `alpine`) were cross-checked against
  `docker-library/official-images` (`library/postgres`, `library/alpine`),
  which is the source of truth for official image tags: `17.12` is the current
  `17.x`, `3.25.0` is the current `3.x` stable. Digests could not be obtained
  without registry access.

## Lockfiles

None applicable: the repository has no language-level package manifests. If
tooling is added later (e.g. a `tools/` directory with Python scripts), commit a
hashed lockfile (`pip-compile --generate-hashes`) alongside it.

## How to refresh the pins

```bash
# Requires a host with registry access (docker + buildx)
for ref in \
  ghcr.io/rustfs/rustfs:1.0.7 \
  ghcr.io/searxng/searxng:2026.12.6-410179429 \
  ghcr.io/berriai/litellm:v1.112.3 \
  docker.io/library/postgres:17.12 \
  docker.io/library/alpine:3.25.0 \
  docker.gitea.com/gitea:<tag> \
  jonasal/devpi-server:<tag>
do
  docker buildx imagetools inspect "$ref" | head -n 5
done
```

Update `docker-compose.yml` with the printed index digest, then verify:

```bash
docker compose config --images   # every image carries a tag or tag@sha256:...
docker compose pull && docker compose up -d
docker compose images
```

## Open items (blocked on registry access / network)

1. `docker.gitea.com/gitea` — pick the gitea release to pin (upstream latest
   stable is v28.4.0) and record its digest. Blocked: `docker.gitea.com` is
   unreachable from this environment (HTTP 403 from the egress proxy), and the
   gitea GHCR package only publishes nightly tags (`28-nightly`, `28-nightly-rootless`).
2. `jonasal/devpi-server` — same situation; Docker Hub unreachable.
3. Digest pinning for `postgres:17.12` and `alpine:3.25.0` (Docker Hub).
4. Acceptance evidence "clean build from scratch succeeds twice with identical
   image IDs" could **not** be produced here: no Docker daemon is available in
   this environment and the registries above are unreachable. After merging,
   run on a network-connected host:

   ```bash
   # Run twice, from two independent fresh checkouts (or after `docker system prune -a`):
   docker compose pull && docker compose up -d
   docker compose images --format json    # save output as run1.json
   # ... repeat in second fresh environment as run2.json
   diff <(jq -r '.Image' run1.json) <(jq -r '.Image' run2.json)   # must be empty
   ```
5. `docker-compose.yml` still publishes ports on `0.0.0.0` — that is
   intentionally out of scope here (issue #3).
6. No CI yet, so the "two clean builds" check is currently manual (issue #4).
