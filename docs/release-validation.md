# Revision 4 public-candidate validation — 1 December 2026

Release candidate: **0.2.0-rc.1**. The results below record the completed implementation validation before final documentation/reference corrections. No model inference, methodological experiments or appraisal regeneration was undertaken.

## Actual results

| Validation | Actual result |
| --- | --- |
| Isolated local production staging, Python 3.13.2 on macOS | 1,047 tests, 30 skips, 0 failures/errors; 1,017 passed |
| Public candidate, fresh temporary Python 3.13.2 environment | 489 tests, 6 skips, 0 failures/errors; 483 passed |
| Preserved public Node UI/passage contracts | 52 independent assertions passed |
| Revision 4 shared investigation / localisation Node contracts | Passed; also invoked through unittest |
| Fresh installation | Installed only `requirements-test.txt` and its declared includes; `scripts/check_install.py` ready; `pip check` found no broken requirements |
| Existing public maintenance controls | All 16 maintenance quotation/checkpoint tests passed, including numbered findings and saved verifier provenance |
| Staging patch reversal | Both patches applied in order and reversed in the opposite order; 21 affected paths restored byte-for-byte |
| Actual candidate UI | Synthetic split view, expanded AI/computational cards, exact PDF highlight and shared investigation inspected; screenshots included |

The fresh environment has no access dependency on a private checkout or model. Tests were run from a self-contained candidate directory with temporary stores. The invocation interpreter was a temporary environment, not an undeclared application dependency.

## Skips and differences

The public run skipped one optional SciPy cross-check and five Playwright/Chromium print-to-PDF tests because those optional tools were not installed. Print endpoint/content, escaping, export and no-write contracts still ran. PDF highlighting was inspected in the actual browser with bundled PDF.js; that is not a fresh Safari-print or Chromium-PDF layout validation. No new cross-platform, live-model or native signing/build claim is made.

The private staging run has 30 skips for external/private saved resources, optional references and checkout-specific checks. It is deliberately larger than the public suite: historical private replays, methodological-evaluation material and experimental pathways are not redistributed. The public suite preserves every pre-existing named public test and adds reviewed synthetic Revision 4 coverage. Private replay cases and fixture adaptations are documented in the transfer inventory and `tests/PROVENANCE.md`; tests were not silently discarded to achieve a pass.

Initial integration runs failed because older mocks did not represent the frozen controller/model-family protocol and because the transfer would have overwritten existing public numbered-list/provenance safeguards. Those public behaviours were retained; mocks were updated without dropping their assertions. A subsequent run exposed the equivalent numbered-list appendix compatibility, also retained from public source. The final fresh-install run above supersedes those failed integration attempts. No change was made to the frozen private implementation.

## Repeat on your computer

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-test.txt
.venv/bin/python -B scripts/check_install.py
.venv/bin/pip check
TEST_STORE="$(mktemp -d -t amr-public-test)"
QWEN_REVIEW_STORE="$TEST_STORE" REVIEWER_STORE="$TEST_STORE" REVIEWER_DEV_STORE="$TEST_STORE"   .venv/bin/python -B -m unittest discover -s tests -v
node tests/ui_contracts.cjs
node tests/rev4_usability_contracts.cjs
.venv/bin/python -B scripts/release_check.py --history
```

The process tests use temporary fake servers with pinned executables; no real model is loaded. Do not start reviews or send questions solely for this release check. Missing optional tools may change skip counts. A source archive without `.git` may additionally skip the Git-mode check; this is not a runtime dependency.

## Meaning of these checks

Regression tests establish software behaviour under the tested conditions. They do not establish methodological accuracy, false-positive/omission rates, generalisation across disciplines or superiority to human peer review. Source metadata checks are not model inference validation. The reviewer retains responsibility for the final appraisal. See [limitations](../README.md#limitations-and-evaluation) and the [sanitisation/reference audit](public-release-audit.md).


## Final documentation/reference checks

Final changes qualify confidential peer-review use, GGUF feature compatibility and Vision page-image disclosure; include both Node suites; clarify pre-release status; and add the confirmed PubMed bibliographic route for the existing Atkinson–Batterham citation. No application code, test behaviour, prompts or execution settings changed after the software results above, so no full-suite rerun was required solely for these text changes. Final local-link, citation metadata, inventory and sanitisation checks were repeated. The targeted PubMed lookup confirms identity only; it does not establish full-text access or evidential support.
