import json
import os
from pathlib import Path
import re
import subprocess
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "build-vime-npu.yml"
DOCKERFILE_PATCH = ROOT / "patches" / "pin-vime-commit.patch"
SOC_VERSION_PATCH = ROOT / "patches" / "persist-soc-version.patch"


class WorkflowContractTests(unittest.TestCase):
    def workflow(self) -> str:
        self.assertTrue(WORKFLOW.is_file(), f"missing workflow: {WORKFLOW}")
        return WORKFLOW.read_text()

    def dockerfile_patch(self) -> str:
        self.assertTrue(
            DOCKERFILE_PATCH.is_file(),
            f"missing Dockerfile patch: {DOCKERFILE_PATCH}",
        )
        return DOCKERFILE_PATCH.read_text()

    def soc_version_patch(self) -> str:
        self.assertTrue(
            SOC_VERSION_PATCH.is_file(),
            f"missing SOC_VERSION patch: {SOC_VERSION_PATCH}",
        )
        return SOC_VERSION_PATCH.read_text()

    def test_supports_daily_polling_and_manual_runs(self) -> None:
        workflow = self.workflow()

        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("schedule:", workflow)
        self.assertRegex(workflow, r"cron:\s*['\"]?17 18 \* \* \*")
        self.assertNotIn('cron: "17 * * * *"', workflow)
        self.assertNotIn("*/15", workflow)

    def test_builds_natively_for_arm64(self) -> None:
        workflow = self.workflow()

        self.assertIn("runs-on: ubuntu-24.04-arm", workflow)
        self.assertIn("--platform linux/arm64", workflow)

    def test_manual_variant_filters_matrix_and_schedule_selects_all_variants(self) -> None:
        workflow = self.workflow()
        self.assertRegex(
            workflow,
            r"\n      variant:\n"
            r"(?:        [^\n]+\n)*?        type: choice\n"
            r"        default: all\n        options:\n"
            r"          - all\n          - a2\n          - a3\n          - a5\n",
        )
        selection = re.search(
            r"variant: .*fromJSON\('([^']+)'\)"
            r"\[github\.event_name == 'workflow_dispatch' && inputs\.variant \|\| 'all'\]",
            workflow,
        )
        self.assertIsNotNone(selection, "build matrix must select A2/A3/A5 on schedule and honor manual choices")
        self.assertEqual(json.loads(selection.group(1)), {
            "all": ["a2", "a3", "a5"],
            "a2": ["a2"],
            "a3": ["a3"],
            "a5": ["a5"],
        })

    def test_both_vime_workflows_offer_manual_branch_selection(self) -> None:
        tag_workflow = (ROOT / ".github/workflows/tag-vime-commit.yml").read_text()
        for workflow, options in (
            (self.workflow(), ("all", "ascend", "main")),
            (tag_workflow, ("ascend", "main")),
        ):
            expected_options = "".join(f"          - {option}\n" for option in options)
            self.assertIsNotNone(re.search(
                r"\n      upstream_branch:\n(?:        [^\n]+\n)*?"
                r"        type: choice\n        default: ascend\n"
                r"        options:\n" + re.escape(expected_options),
                workflow,
            ))
        self.assertIn('--upstream-branch "${UPSTREAM_BRANCH}"', tag_workflow)

    def test_scheduled_and_manual_all_select_both_branches(self) -> None:
        selection = re.search(
            r"upstream_branch: .*fromJSON\('([^']+)'\)"
            r"\[github\.event_name == 'workflow_dispatch' && \(inputs\.upstream_branch \|\| 'ascend'\) \|\| 'all'\]",
            self.workflow(),
        )
        self.assertIsNotNone(selection, "scheduled builds must cover both upstream branches")
        self.assertEqual(json.loads(selection.group(1)), {
            "all": ["ascend", "main"],
            "ascend": ["ascend"],
            "main": ["main"],
        })

    def test_target_tag_includes_the_selected_branch(self) -> None:
        workflow = self.workflow()
        self.assertIn("UPSTREAM_BRANCH: ${{ matrix.upstream_branch }}", workflow)
        self.assertIn("TARGET_TAG: ${{ format('{0}-{1}', matrix.upstream_branch, matrix.variant) }}", workflow)
        self.assertNotRegex(workflow, r"vime(?:-a[235])?-latest")

    def test_defines_a3_a2_and_a5_build_variants(self) -> None:
        workflow = self.workflow()

        expected = {
            "SOC_VERSION": {"a2": "ascend910b1", "a3": "ascend910_9391", "a5": "ascend950dt_9582"},
        }
        for env, mapping in expected.items():
            with self.subTest(env=env):
                setting = re.search(rf"{env}: .*fromJSON\('([^']+)'\)\[matrix\.variant\]", workflow)
                self.assertIsNotNone(setting)
                self.assertEqual(json.loads(setting.group(1)), mapping)
        self.assertIn("Resolve base image from the pinned Dockerfile", workflow)
        self.assertIn("--build-arg \"BASE_IMAGE_REF=${base_image_ref}\"", workflow)

    def test_publishes_only_the_selected_branch_tags(self) -> None:
        workflow = self.workflow()

        self.assertIn("IMAGE: quay.io/ascend/vime", workflow)
        self.assertIn('${IMAGE}:${TARGET_TAG}', workflow)
        self.assertIn("push-by-digest=true", workflow)
        self.assertIn("docker buildx imagetools create", workflow)
        self.assertNotRegex(workflow, r"vime-[0-9a-f]{7,40}")

    def test_branch_label_is_verified_before_the_rolling_tag_is_moved(self) -> None:
        workflow = self.workflow()
        verify = workflow.find("- name: Verify built image before promotion")
        promote = workflow.find("- name: Verify upstream HEAD before promotion")
        self.assertGreaterEqual(verify, 0)
        self.assertLess(verify, promote)
        self.assertIn('--label "io.vime.source-branch=${UPSTREAM_BRANCH}"', workflow)
        self.assertIn('io.vime.source-branch', workflow[verify:promote])

    def test_image_metadata_with_wrong_branch_fails_verification(self) -> None:
        step = self.workflow().split("- name: Verify built image before promotion\n", 1)[1]
        step = step.split("\n      - name:", 1)[0]
        script = textwrap.dedent(step.split("        run: |\n", 1)[1])
        digest = "sha256:" + "a" * 64
        config = {
            "architecture": "arm64",
            "os": "linux",
            "config": {
                "Labels": {
                    "org.opencontainers.image.revision": "b" * 40,
                    "io.vime.source-branch": "ascend",
                    "io.vime.base-image-repository": "quay.io/atlas-ci/vllm-ascend",
                    "io.vime.base-image-tag": "v0.32.0-bf07462-a2",
                    "io.vime.base-image-digest": digest,
                    "io.vime.soc-version": "ascend910b1",
                },
                "Env": ["SOC_VERSION=ascend910b1"],
            },
        }
        result = subprocess.run(
            ["bash", "-c", 'docker() { printf "%s\\n" "$IMAGE_CONFIG"; }\n' + script],
            env={
                **os.environ,
                "IMAGE_CONFIG": json.dumps(config),
                "IMAGE": "quay.io/ascend/vime",
                "BUILD_DIGEST": digest,
                "SOURCE_SHA": "b" * 40,
                "UPSTREAM_BRANCH": "main",
                "BASE_IMAGE_REPOSITORY": "quay.io/atlas-ci/vllm-ascend",
                "BASE_IMAGE_TAG": "v0.32.0-bf07462-a2",
                "BASE_IMAGE_DIGEST": digest,
                "SOC_VERSION": "ascend910b1",
            },
            text=True,
            capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("source branch", result.stdout + result.stderr)

    def test_both_manual_workflows_offer_a5(self) -> None:
        for name in ("build-vllm-ascend.yml", "tag-vime-commit.yml"):
            workflow = (ROOT / ".github/workflows" / name).read_text()
            self.assertIn("          - a5\n", workflow)

    def test_uses_the_upstream_revision_as_the_image_identity(self) -> None:
        workflow = self.workflow()
        dockerfile_patch = self.dockerfile_patch()
        soc_version_patch = self.soc_version_patch()

        self.assertIn("org.opencontainers.image.revision", workflow)
        self.assertIn("io.vime.base-image-tag", workflow)
        self.assertIn("io.vime.base-image-repository", workflow)
        self.assertIn("io.vime.base-image-digest", workflow)
        self.assertIn("io.vime.soc-version", workflow)
        self.assertIn("VIME_COMMIT", workflow)
        self.assertIn("BASE_IMAGE_TAG", workflow)
        self.assertIn("SOC_VERSION", workflow)
        self.assertIn("ARG VIME_COMMIT", dockerfile_patch)
        self.assertIn("ENV SOC_VERSION=$SOC_VERSION", soc_version_patch)
        self.assertRegex(
            dockerfile_patch,
            r"git(?: -C \S+)? fetch --depth 1 origin.*VIME_COMMIT",
        )

    def test_only_applies_compatibility_patches_when_upstream_needs_them(self) -> None:
        workflow = self.workflow()

        self.assertRegex(workflow, r"if grep -Eq .*ARG VIME_COMMIT")
        self.assertRegex(workflow, r"if grep -Eq .*ENV SOC_VERSION")
        self.assertNotIn("if rg -q", workflow)

    def test_rechecks_upstream_head_before_promoting_latest(self) -> None:
        workflow = self.workflow()

        self.assertIn("Verify upstream HEAD before promotion", workflow)
        self.assertRegex(workflow, r"if .*current_sha.*SOURCE_SHA")
        self.assertIn("Skip stale promotion", workflow)

    def test_logs_in_with_repository_secrets_and_password_stdin(self) -> None:
        workflow = self.workflow()

        self.assertIn("secrets.QUAY_USERNAME", workflow)
        self.assertIn("secrets.QUAY_TOKEN", workflow)
        self.assertIn("--password-stdin", workflow)
        self.assertNotRegex(workflow, r"docker login[^\n]*(?:\s-p\s|--password\s)")


if __name__ == "__main__":
    unittest.main()
