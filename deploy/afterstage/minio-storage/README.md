# AfterStage private S3 storage (opt-in)

This overlay is deliberately excluded from `deploy/afterstage/kustomization.yaml`.
It creates no live resources unless an operator explicitly adds it to the
production overlay. Even when included, MinIO and its tunnel start at zero
replicas and the bootstrap Job is suspended. Do not enable media uploads until
the runbook gates below pass.

## Resource and access contract

- A new, isolated `local-path` PVC requests 8 GiB. It does not reuse or alter
  the existing `afterstage-media` PVC. A 7 GiB MinIO bucket quota leaves space
  for filesystem overhead. `local-path` does not enforce a node-wide disk cap;
  verify node free space and alerting before activation.
- MinIO requests 250m CPU/768 MiB and is limited to 2 CPU/2 GiB. The bootstrap
  Job is limited to 250m/256 MiB. Console port 9001 has no Service or route.
- The `afterstage-media` bucket is private, has no anonymous policy, and uses a
  dedicated application principal scoped to that bucket. MinIO community
  builds do not implement bucket CORS APIs; the server-level CORS allowlist is
  restricted to `https://afterstage.ar`. Its S3 CORS response headers (ETag,
  range and checksum metadata) must be verified by the synthetic browser test
  before enabling the client.
- The MinIO stale-upload sweeper removes incomplete multipart state after
  24 hours. `staging/` objects expire after one day and quarantine objects
  after seven days. The scanner/promoter
  must keep uploads quarantined until CLEAN; this storage lifecycle does not
  itself promote or authorize a media object.
- `afterstage-minio-tunnel` is a separate zero-replica connector to the
  existing Cloudflare tunnel. Configure the remote hostname
  `media-upload.afterstage.ar` to route only to
  `http://afterstage-minio:9000`; do not add a console hostname. Presigning must
  use that exact HTTPS host, path-style S3 URLs and a short expiration. Verify
  the account's maximum request-body allowance supports the full 200 MiB
  object before enabling; the tunnel/edge limit has not been verified here.

## SOPS secret contract

Add these keys to the separately governed, encrypted
`Afterstage-media/afterstage-secrets` project only after the infrastructure
review. This repository contains names only, no values:

- Secret `afterstage-minio-secrets`: `MINIO_ROOT_USER`, `MINIO_ROOT_PASSWORD`,
  `AFTERSTAGE_S3_ACCESS_KEY`, `AFTERSTAGE_S3_SECRET_KEY`,
  `AFTERSTAGE_S3_BACKUP_ACCESS_KEY`, `AFTERSTAGE_S3_BACKUP_SECRET_KEY`,
  `BACKUP_S3_ENDPOINT`, `BACKUP_S3_BUCKET`, `BACKUP_S3_ACCESS_KEY`, and
  `BACKUP_S3_SECRET_KEY`.
- The existing `afterstage-cloudflared` Secret continues to supply
  `TUNNEL_TOKEN`; no new token or tunnel is created here.
- Backend configuration, once the S3 adapter is merged, should use internal
  endpoint `http://afterstage-minio:9000` for trusted operations and
  `https://media-upload.afterstage.ar` as the presign endpoint. Keep its
  feature flag and scanner URL disabled until end-to-end verification.

Use distinct random root and application credentials. Do not put encrypted
secret payloads in this repository or copy Orux credentials. The bootstrap
Job does not rotate an existing MinIO application key; use a documented
two-key rotation and verify rollback before changing it.

## Backup and restore gate

No separate backup target or working backup schedule is currently verified for
the AfterStage cluster. The daily 02:31 UTC `afterstage-minio-snapshot`
CronJob is present but suspended. It uses a read-only principal on MinIO and a
separate write-only destination credential, writes timestamped snapshots over
HTTPS, and never removes prior snapshots. Do not claim the 8 GiB PVC is a
backup. Before unsuspending the CronJob, identify an existing, separately
stored encrypted backup destination with enough capacity, enforce target-side
encryption/versioning and 14-day retention, and add its endpoint/bucket/keys to
SOPS. Then run a synthetic snapshot and restore into a disposable PVC. Record
restore evidence and check object hashes before enabling uploads. Never back
up to the same node/PVC as the live bucket.

## Image provenance

MinIO removed its anonymous community images from the formerly used registries.
These manifests pin immutable digests of the `ghcr.io/netvark` preservation
images for the official MinIO releases. Verify the release source and image
provenance through the project security review before first activation; do not
replace these digests with floating tags. The overlay remains disabled while
that review is pending.

## Render and rollout

CI renders this opt-in overlay and checks that it remains disconnected from the
live production Kustomization, private, bounded, pinned and disabled. A render
is not a rollout. Once infrastructure prerequisites are available, deploy and
test in an isolated namespace with synthetic files only: direct multipart
presigns, exact Content-Length, ETag/CORS visibility, 90% interruption/resume,
quota overflow, abort lifecycle, private anonymous denial, range reads,
scanner CLEAN/reject/failure and restore hash verification. Do not publish
real media as a deployment test.
