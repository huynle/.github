import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/container-release.yml").read_text()


def inline_validator():
    match = re.search(r"python3 - <<'PY'\n(?P<body>.*?)\n\s+PY$", WORKFLOW, re.MULTILINE | re.DOTALL)
    if not match:
        raise AssertionError("inline validator heredoc not found")
    lines = match.group("body").splitlines()
    indentation = min(len(line) - len(line.lstrip()) for line in lines if line.strip())
    return "\n".join(line[indentation:] for line in lines) + "\n"


def run_validator(**overrides):
    payload = {
        "INPUT_IMAGE": "ghcr.io/huynle/example-app",
        "INPUT_CONTEXT": ".",
        "INPUT_DOCKERFILE": "Dockerfile",
        "INPUT_PLATFORMS": "linux/amd64",
        "INPUT_BUILD_ARGS_JSON": '{"APP_ENV":"production","REVISION":"abc-123"}',
        "INPUT_RUNNER": "self-hosted",
        "INPUT_SHA": "0123456789abcdef0123456789abcdef01234567",
        "INPUT_TAG_SCHEME": "default",
    }
    variables = {"VARS_CI_RUNNER": overrides.pop("vars_ci_runner", "")}
    payload.update({f"INPUT_{key.upper()}": value for key, value in overrides.items()})
    payload.update(variables)
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "output"
        result = subprocess.run(
            [sys.executable, "-c", inline_validator()],
            text=True,
            capture_output=True,
            env={**os.environ, **payload, "GITHUB_OUTPUT": str(output)},
        )
        values = output.read_text() if output.exists() else ""
    return result, values


class ValidateInputsTests(unittest.TestCase):
    def test_valid_input_emits_normalized_values(self):
        result, output = run_validator()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("short_sha=0123456789ab", output)
        self.assertIn("build_args<<", output)
        self.assertIn("APP_ENV=production", output)

    def test_tag_scheme_accepts_default_and_sha_only(self):
        for scheme in ("default", "sha-only"):
            with self.subTest(scheme=scheme):
                result, output = run_validator(tag_scheme=scheme)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"tag_scheme={scheme}\n", output)

    def test_tag_scheme_rejects_unknown_values(self):
        for scheme in ("", "latest", "sha_only", "SHA-ONLY", "default,sha-only"):
            with self.subTest(scheme=scheme):
                result, _ = run_validator(tag_scheme=scheme)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("tag-scheme must be default or sha-only", result.stderr)

    def test_rejects_unsafe_paths(self):
        for field, value in (("context", "/tmp/build"), ("context", "../app"), ("dockerfile", "app/../../Dockerfile")):
            with self.subTest(field=field, value=value):
                result, _ = run_validator(**{field: value})
                self.assertNotEqual(result.returncode, 0)

    def test_rejects_malformed_image_platform_and_runner(self):
        cases = (
            {"image": "docker.io/huynle/app"},
            {"image": "ghcr.io/Huynle/App"},
            {"platforms": "linux/amd64; id"},
            {"platforms": "linux/amd64,linux/arm/v7"},
            {"runner": '["self-hosted","prod"]'},
        )
        for case in cases:
            with self.subTest(case=case):
                result, _ = run_validator(**case)
                self.assertNotEqual(result.returncode, 0)

    def test_rejects_unstructured_or_multiline_build_args(self):
        cases = ("FOO=bar", '["FOO=bar"]', '{"BAD-KEY":"x"}', '{"FOO":"ok\\nbad"}', '{"FOO":{"nested":true}}', '{"FOO":"$(id)"}', '{"FOO":"`id`"}')
        for value in cases:
            with self.subTest(value=value):
                result, _ = run_validator(build_args_json=value)
                self.assertNotEqual(result.returncode, 0)

    def test_accepts_empty_build_args_and_hosted_runner(self):
        result, output = run_validator(build_args_json="{}", runner="ubuntu-latest")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("build_args= ", output)

    def test_ci_runner_resolves_the_callers_variable_or_hosted(self):
        for runner in ("ci-runner", ""):
            with self.subTest(runner=runner):
                result, output = run_validator(runner=runner, vars_ci_runner="")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('runner="ubuntu-latest"', output)
                result, output = run_validator(runner=runner, vars_ci_runner='["self-hosted","amos","ci"]')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('runner=["self-hosted","amos","ci"]', output)

    def test_legacy_runner_values_are_unchanged(self):
        for runner, labels in (("self-hosted", '["self-hosted","amos"]'), ("github-ci", '["self-hosted","github-ci"]'),
                               ("ubuntu-latest", '"ubuntu-latest"')):
            with self.subTest(runner=runner):
                result, output = run_validator(runner=runner, vars_ci_runner='["self-hosted","amos","ci"]')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"runner={labels}", output)


if __name__ == "__main__":
    unittest.main()
