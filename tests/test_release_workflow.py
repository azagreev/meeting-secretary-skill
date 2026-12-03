import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github/workflows/release.yml"
CREATE_CALLED = "SIMULATED_RELEASE_CREATE"


def find_bash():
    if os.name != "nt":
        return shutil.which("bash")
    git = shutil.which("git")
    if git:
        candidate = Path(git).resolve().parents[1] / "bin/bash.exe"
        if candidate.is_file():
            return str(candidate)
    return None


BASH = find_bash()

# Run the workflow shell block with no real git, gh, or other commands on PATH.
MOCK_COMMANDS = r"""
export PATH=""
gh() {
  if [[ $# == 5 && "$1" == api && "$2" == repos/synthetic/repository/releases &&
        "$3" == --paginate && "$4" == --jq && "$5" == '.[].tag_name' ]]; then
    printf '%s\n' "$MOCK_RELEASE_TAGS"
    return "$MOCK_RELEASE_STATUS"
  fi
  if [[ "${1-}" == release && "${2-}" == create ]]; then
    printf 'SIMULATED_RELEASE_CREATE\n'
    printf '%s\n' "${@:3}"
    return 0
  fi
  exit 99
}
git() {
  if [[ $# == 5 && "$1" == ls-remote && "$2" == --exit-code && "$3" == --tags &&
        "$4" == origin && "$5" == "refs/tags/$TAG" ]]; then
    return "$MOCK_TAG_STATUS"
  fi
  exit 98
}
"""


@unittest.skipUnless(WORKFLOW.is_file(), "Release workflow tests require a repository checkout")
class ReleaseWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        steps = cls.workflow["jobs"]["release"]["steps"]
        publish_steps = [step for step in steps
                         if step.get("name") == "Create stable GitHub release and tag"]
        if len(publish_steps) != 1 or "run" not in publish_steps[0]:
            raise AssertionError("Expected one shell step named 'Create stable GitHub release and tag'")
        cls.publish = publish_steps[0]["run"]
        validation_steps = [step for step in steps if step.get("name") == "Validate explicitly requested tag"]
        if len(validation_steps) != 1 or "run" not in validation_steps[0]:
            raise AssertionError("Expected one step named 'Validate explicitly requested tag'")
        cls.validation_step = validation_steps[0]
        validator_lines = cls.validation_step["run"].splitlines()
        if validator_lines[0] != "python - <<'PY'" or validator_lines[-1] != "PY":
            raise AssertionError("Expected inline Python in the tag validation step")
        cls.validate_tag = "\n".join(validator_lines[1:-1])

    def test_dispatch_requires_explicit_tag_without_stale_default(self):
        field = self.workflow["on"]["workflow_dispatch"]["inputs"]["tag"]
        self.assertEqual(field["required"], "true")
        self.assertNotIn("default", field)
        self.assertEqual(self.validation_step["env"]["REQUESTED_TAG"],
                         "${{ inputs.tag || github.event.issue.body }}")

    def test_validation_exports_only_the_exact_stable_tag_with_release_notes(self):
        prior_env = "EXISTING=preserved\n"
        wrong_tag = "Requested stable tag must match plugin.json"
        cases = (
            ("exact manifest tag", "1.1.0", "v1.1.0", True, None),
            ("plain tag with surrounding issue-body whitespace", "1.1.0", "\r\nv1.1.0\r\n", True, None),
            ("old release", "1.1.0", "v1.0.0", True, wrong_tag),
            ("no v prefix", "1.1.0", "1.1.0", True, wrong_tag),
            ("prerelease request for stable manifest", "1.1.0", "v1.1.0-rc.1", True, wrong_tag),
            ("prerelease matching manifest and notes", "1.1.0-rc.1", "v1.1.0-rc.1", True, wrong_tag),
            ("empty issue", "1.1.0", "", True, wrong_tag),
            ("additional issue-body text", "1.1.0", "v1.1.0\nTAG=v2.0.0", True, wrong_tag),
            ("missing notes for current tag", "1.1.0", "v1.1.0", False, "Missing release notes"),
        )
        for name, version, requested_tag, notes_exist, refusal in cases:
            with self.subTest(name), tempfile.TemporaryDirectory() as work:
                path = Path(work)
                manifest_tag = f"v{version}"
                (path / "plugin.json").write_text(json.dumps({"version": version}), encoding="utf-8")
                notes_directory = path / "docs/releases"
                notes_directory.mkdir(parents=True)
                if notes_exist:
                    (notes_directory / f"{manifest_tag}.md").write_text("# Notes\n", encoding="utf-8")
                    (notes_directory / "v1.0.0.md").write_text("# Old notes\n", encoding="utf-8")
                env_path = path / "workflow.env"
                env_path.write_text(prior_env, encoding="utf-8")
                env = {**os.environ, "REQUESTED_TAG": requested_tag, "GITHUB_ENV": str(env_path)}
                result = subprocess.run([sys.executable, "-I", "-c", self.validate_tag], cwd=path,
                                        env=env, capture_output=True, encoding="utf-8", timeout=15)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.returncode, int(refusal is not None), result.stderr)
                self.assertEqual(result.stderr.strip(), refusal or "")
                expected = prior_env if refusal else f"{prior_env}TAG={manifest_tag}\n"
                self.assertEqual(env_path.read_text(encoding="utf-8"), expected)

    @unittest.skipUnless(BASH, "Bash is needed to check the actual workflow shell block")
    def test_creation_requires_successful_checks_and_both_refs_absent(self):
        release_exists = ("stdout", "Release already exists; refusing overwrite")
        tag_exists = ("stdout", "Tag already exists; refusing overwrite")
        release_lookup_failed = ("stderr", "Could not list existing releases")
        cases = (
            ("release exists", 0, "v1.1.0", 0, release_exists),
            ("release remains after its tag is deleted", 0, "v1.0.0\nv1.1.0", 2, release_exists),
            ("tag exists without release", 0, "", 0, tag_exists),
            ("empty release list and tag absent", 0, "", 2, None),
            ("similar release tag and exact tag absent", 0, "v1.1.01\nv1.0.0", 2, None),
            ("tag lookup connection error", 0, "", 128,
             ("stderr", "Could not verify remote tag (git status 128)")),
            ("unexpected tag lookup error", 0, "", 129,
             ("stderr", "Could not verify remote tag (git status 129)")),
            ("release lookup failed", 1, "", 2, release_lookup_failed),
            ("release lookup demands authentication", 4, "", 2, release_lookup_failed),
            ("release lookup fails after returning a page", 1, "v1.0.0", 2, release_lookup_failed),
        )
        for title, release_status, release_tags, tag_status, refusal in cases:
            with self.subTest(title):
                env = {**os.environ, "BASH_ENV": "", "ENV": "", "GH_TOKEN": "", "GITHUB_TOKEN": "",
                       "TAG": "v1.1.0", "GITHUB_REPOSITORY": "synthetic/repository",
                       "GITHUB_SHA": "a" * 40, "MOCK_RELEASE_TAGS": release_tags,
                       "MOCK_RELEASE_STATUS": str(release_status), "MOCK_TAG_STATUS": str(tag_status)}
                result = subprocess.run([BASH, "--noprofile", "--norc", "-s"], cwd=ROOT,
                                        input=MOCK_COMMANDS + "\n" + self.publish, env=env,
                                        capture_output=True, encoding="utf-8", timeout=15)
                message = f"{result.returncode}\n{result.stdout}\n{result.stderr}"
                output = result.stdout.splitlines()
                expect_create = refusal is None
                self.assertEqual(CREATE_CALLED in output, expect_create, message)
                if expect_create:
                    self.assertEqual(result.returncode, 0, message)
                    args = output[output.index(CREATE_CALLED) + 1:]
                    self.assertEqual(args[0], env["TAG"], message)
                    self.assertEqual(args[args.index("--target") + 1], env["GITHUB_SHA"], message)
                    self.assertEqual(args[args.index("--notes-file") + 1], f'docs/releases/{env["TAG"]}.md', message)
                else:
                    self.assertEqual(result.returncode, 1, message)
                    stream, reason = refusal
                    expected_stdout = reason if stream == "stdout" else ""
                    expected_stderr = reason if stream == "stderr" else ""
                    self.assertEqual(result.stdout.strip(), expected_stdout, message)
                    self.assertEqual(result.stderr.strip(), expected_stderr, message)


if __name__ == "__main__":
    unittest.main()
