# vime-build

Builds ARM64 Vime NPU images from
[`vllm-project/vime`](https://github.com/vllm-project/vime) and publishes them to
`quay.io/ascend/vime` by upstream branch and hardware variant.

| Upstream branch | A2 | A3 | A5 |
| --- | --- | --- | --- |
| `ascend` | `ascend-a2` | `ascend-a3` | `ascend-a5` |
| `main` | `main-a2` | `main-a3` | `main-a5` |

The old `vime-a2-latest`, `vime-latest`, and `vime-a5-latest` tags remain
historical references. The build publishes updates to the branch tags above.

## Triggering

[The workflow](.github/workflows/build-vime-npu.yml) polls both upstream
branches (`ascend` and `main`) once per day at 18:17 UTC
(02:17 Asia/Shanghai) for A2, A3, and A5. For manual runs, select
`upstream_branch=ascend`, `main`, or `all` (both branches) and
`variant=a2`, `a3`, `a5`, or `all`. The defaults are `ascend` and `all`.
Building `main` requires `docker/Dockerfile.npu` on that branch.

Each build checks out a pinned commit of the selected branch and reads the
base-image repository and tag from its `docker/Dockerfile.npu`.
For each variant it changes only the trailing hardware suffix (`-a2`, `-a3`,
or `-a5`), preserving the Dockerfile's repository and version/commit prefix. It
resolves that tag to a digest and builds `FROM` the immutable digest. Each
variant compares the Vime HEAD, base-image digest, and SOC version with its
published image before deciding whether to rebuild.

Single-stage and multi-stage Dockerfiles are supported. A global
`BASE_IMAGE_REF` pins every vLLM-Ascend-based builder and runtime stage to the
selected digest, preserving independent images such as the Rust toolchain and
all stage aliases and cross-stage copies.

Because GitHub Actions cannot subscribe to a push event in an unrelated
repository, polling is used instead of an upstream `push` trigger.

## Required secrets

Configure these repository Actions secrets:

- `QUAY_USERNAME`: the Quay user or robot name, for example
  `ascend+ascend_bot`.
- `QUAY_TOKEN`: the corresponding Quay password/token with push access to
  `ascend/vime`.

The workflow logs in through `--password-stdin`; credentials are never stored
in the workflow file.

## Publishing behavior

The A2, A3 and A5 matrix jobs run natively on GitHub's `ubuntu-24.04-arm` runners
and produce `linux/arm64` images. Each job pushes its result by digest and
verifies the image metadata, including `io.vime.source-branch`. It checks the
selected branch's HEAD before updating the branch tag and verifies the published
digest. A build that became stale while running is not promoted.

Until the upstream Dockerfile natively supports the required build arguments,
the job applies compatibility patches so `/root/vime` is checked out at the
exact revision recorded in the image label and `SOC_VERSION` is persisted. The
patches are skipped automatically once upstream has those capabilities. The
Dockerfile's import check runs during the build; the hosted runner has no
Ascend NPU, so the workflow does not run hardware tests.

The image is large, so the workflow reclaims preinstalled SDK space before
building. If the standard runner still runs out of disk, switch the job to an
ARM64 runner with a larger disk.

## Manually add commit tags to published Vime branch images

[`tag-vime-commit.yml`](.github/workflows/tag-vime-commit.yml), **Tag Vime latest
with commit**, runs only through `workflow_dispatch`. Select the upstream branch
and `variant=all`, `a2`, `a3`, or `a5`. The default `publish=false` previews the operation. Set
`publish=true` to create tags using the existing `QUAY_USERNAME` / `QUAY_TOKEN`
Secrets for `quay.io/ascend/vime`.

| Upstream branch | Example source tag | Example commit tag |
| --- | --- | --- |
| `ascend` | `ascend-a2` | `ascend-<Vime-first-7-SHA>-a2` |
| `main` | `main-a2` | `main-<Vime-first-7-SHA>-a2` |

The SHA comes from the published image's full `org.opencontainers.image.revision`
label, not the current GitHub branch HEAD or the vLLM/Ascend dependency versions.
The script captures the source digest first, then reads metadata and creates the
new tag from that immutable digest. The branch tag can advance while the
commit tag continues to identify the captured image.

The source branch comes from the image label. An unlabeled Ascend image is
accepted during migration if its digest matches the original Ascend alias for
that hardware variant.

All selected variants are checked before any write. A missing/invalid revision,
unexpected source/branch/platform/SOC, or a destination pointing to another digest
fails explicitly. An already matching destination is a successful no-op. A
different digest is never overwritten, even when the commit is unchanged but
dependencies were rebuilt. If the A2/A3/A5 images contain different commits,
each gets its own correctly derived tag, shown in the Actions summary.

Preview the current Ascend images:

```bash
gh workflow run tag-vime-commit.yml --repo Meihan-chen/vime-build \
  -f upstream_branch=ascend -f variant=all -f publish=false
```

Publish the commit tags manually:

```bash
gh workflow run tag-vime-commit.yml --repo Meihan-chen/vime-build \
  -f upstream_branch=ascend -f variant=all -f publish=true
```

Each run snapshots the selected branch tags afresh. A preview does not freeze a later run's
source. Inspect the summary for the full source SHA, digest and destination.

## Independent pinned vLLM Ascend builds

[`build-vllm-ascend.yml`](.github/workflows/build-vllm-ascend.yml) is a separate
workflow with **only a manual `workflow_dispatch` trigger**. It does not call or
update the Vime workflow and does not run on a schedule, push, or PR event.

It builds the upstream vLLM Ascend Dockerfiles from a full Ascend commit SHA.
The matching vLLM SHA is read from `.github/vllm-main-verified.commit` at that
exact Ascend commit. The build checks out Ascend (including its submodules),
rechecks the verified file, and passes the full vLLM SHA as `VLLM_COMMIT`.
Missing/invalid commits or unsupported Dockerfiles cause an error instead of
falling back to the upstream default release tag.

For the known FLA 26.9.1 mirror download block, a temporary adapter uses the
official GitHub release with pinned A2/A3/A5 ARM64 SHA256 checksums and checks the
download before compilation. Existing GitHub downloads are preserved; unknown
mirror versions or layouts fail early and require an adapter update.

| Input | Required | Meaning |
| --- | --- | --- |
| `ascend_commit` | Yes | Full 40-character SHA in `vllm-project/vllm-ascend` |
| `variant` | Yes; default `all` | `a2`, `a3`, `a5`, or `all`; all three build natively for `linux/arm64` |
| `publish` | Yes; default `false` | `false`: full local build and validation; `true`: publish to atlas-ci |

| Variant | Dockerfile from the pinned commit | SOC_VERSION |
| --- | --- | --- |
| A2 | `Dockerfile` | `ascend910b1` |
| A3 | `Dockerfile.a3` | `ascend910_9391` |
| A5 | `Dockerfile.a5` | `ascend950dt_9582` |

`all` selects all three variants. Historical commits must include `Dockerfile.a5`
to build A5; otherwise select `a2` or `a3`. A5 builds pass `MAX_JOBS=2` and
`CARGO_BUILD_JOBS=2` to limit compilation parallelism on the hosted runner.

The Vime workflow requires the matching base tag for each selected variant to
already exist. For example, if the Vime Dockerfile declares
`v0.32.0-bf07462-a3`, first build Ascend commit
`bf074627d11b65dfb41720355ba2c08725c0e0d1` with `variant=a5` and `publish=true`
to create `quay.io/atlas-ci/vllm-ascend:v0.32.0-bf07462-a5`. The workflows remain
independent. Commit tagging with `all` requires all three source tags for the
selected branch.

### Separate atlas-ci credentials

For `publish=true`, add both as **repository Secrets**, not Variables, in Settings → Secrets and
variables → Actions:

- `ATLAS_CI_QUAY_USERNAME`: the Quay user/robot name with access to the target.
- `ATLAS_CI_QUAY_TOKEN`: its token with write access to
  `quay.io/atlas-ci/vllm-ascend`.

These credentials are separate from the existing Vime `QUAY_*` secrets.
Validation with `publish=false` does not use Quay credentials or inspect the
destination repository; public build dependencies are still downloaded.

### Historical release prefix

The resolver uses the vLLM commit's **committer timestamp** as the cutoff. It
reads all pages of GitHub Releases, keeps non-draft, non-prerelease releases
whose tags exactly match `vMAJOR.MINOR.PATCH`, and selects the most recently
published release **strictly before** that cutoff. It resolves each candidate
tag to its commit (including annotated tags) and excludes tags pointing to the
vLLM commit itself. Release `created_at`, `target_commitish`, today's latest
tag, version-number ordering, and `git describe` are not used for selection.

If two eligible releases have the same publication timestamp, the higher
numeric version wins. If no eligible release exists, resolution fails with an
explanation. The prefix describes release timing, not Git ancestry or a claim
that the image contains the release's exact code.

Only the **image tag** uses this release prefix. The actual vLLM code remains
pinned to the SHA from the verified file:

```text
quay.io/atlas-ci/vllm-ascend:<previous-release>-<Ascend-first-7-SHA>-a2
quay.io/atlas-ci/vllm-ascend:<previous-release>-<Ascend-first-7-SHA>-a3
quay.io/atlas-ci/vllm-ascend:<previous-release>-<Ascend-first-7-SHA>-a5
```

For example, Ascend `bf074627d11b65dfb41720355ba2c08725c0e0d1` records vLLM
`544f182d9f0c9bfe8bd7645525951d5e3692a542` (2026-10-23). Its prefix is `v0.32.0`
(published 2026-10-18), giving `v0.32.0-bf07462-a2`, `v0.32.0-bf07462-a3`,
and `v0.32.0-bf07462-a5`.

### Run and inspect

```bash
gh workflow run build-vllm-ascend.yml --repo Meihan-chen/vime-build \
  -f ascend_commit=bf074627d11b65dfb41720355ba2c08725c0e0d1 \
  -f variant=all -f publish=true
```

For a full build without uploading images (no Quay credentials needed):

```bash
gh workflow run build-vllm-ascend.yml --repo Meihan-chen/vime-build \
  -f ascend_commit=bf074627d11b65dfb41720355ba2c08725c0e0d1 \
  -f variant=all -f publish=false
```

To preview resolution locally without building or pushing an image:

```bash
python3 scripts/resolve_ascend_build.py \
  --ascend-commit bf074627d11b65dfb41720355ba2c08725c0e0d1 --variant all
```

The resolver requires Python 3.10+ and an authenticated `gh` CLI (Actions uses
its built-in `GITHUB_TOKEN`). Its JSON output and Actions summary show both full
SHAs, the cutoff timestamp, selected release/publication time, and image tags.

Each image records these labels:

| Label | Value |
| --- | --- |
| `org.opencontainers.image.source` | Upstream vLLM Ascend repository URL |
| `org.opencontainers.image.revision` | Full Ascend SHA |
| `org.opencontainers.image.version` | Complete generated image tag |
| `org.opencontainers.image.created` | UTC build timestamp |
| `io.vllm-ascend.vllm-revision` | Full verified vLLM SHA |
| `io.vllm-ascend.soc-version` | A2/A3/A5 SOC version |
| `io.vllm-ascend.build-url` | GitHub Actions Run URL |
| `io.vllm-ascend.build-revision` | Build-configuration repository SHA |
| `io.vllm-ascend.build-recipe` | Hash of this workflow and resolver |

Matching source commits, platform, SOC, and build recipe reuse an existing
image. A tag that has different or missing source/platform metadata is rejected
instead of overwritten, including a seven-character SHA collision. Changing
the build recipe can rebuild the same source tag, so consumers needing the
exact artifact should use its digest, reported in the Actions summary.

Builds use an inline registry cache, upload by digest, verify the architecture,
source labels and SOC environment, then publish the final tag and verify its
digest. They do not publish a rolling `main` or `latest` tag. A2/A3 failures are
independent. GitHub-hosted CPU runners do not validate NPU execution; source
pinning also does not freeze mutable CANN base tags or unpinned APT/pip packages.

With `publish=false`, the job always builds, exports a local OCI layout on the
ephemeral runner, validates the manifest/config hashes and the same source/SOC
metadata, and reports the local digest. It skips login, destination lookup,
digest upload, and tag publication. No image or image archive is uploaded. This
mode validates the build/export path but cannot validate Quay write permissions.

Resolver tests and workflow linting:

```bash
python3 -m unittest discover -v
actionlint
```
