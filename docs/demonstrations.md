# Synthetic demonstration and screenshot provenance

These are screenshots of the actual candidate interface, rendered using its bundled PDF.js. All content is fictional software-test material, not an academic study, confidential review or live model output. They demonstrate controls and data flow, not methodological accuracy.

The existing public `tests/fixtures.py` provides the invented ceramic-tile document, authored appraisal, scripted verifier responses and minimal PDF generator. The computational sentence is an existing synthetic case in `tests/test_rev4_navigation.py`. `examples/synthetic_demo.py` combines those fixtures into a temporary saved review, attaches a synthetic PDF and disables inference. The displayed model-server-unreachable state is intentional.

Run from this checkout, after installing the declared dependencies:

```sh
.venv/bin/python -B examples/synthetic_demo.py
```

Open the loopback address printed by the script. Port 8094 must be free. Ctrl+C stops the demo and removes its temporary store. Do not use this fixture server for real manuscripts. It is not part of normal application startup and does not alter application functionality, prompts, resources or model settings.

## Critical Appraisal beside the original synthetic document

![Actual split-screen appraisal using fictional tile-bench data](images/synthetic-appraisal.jpg)

## Expanded Evidence Card and exact PDF highlighting

![Synthetic Evidence Card with a highlighted original PDF sentence](images/synthetic-evidence-card.jpg)

A located sentence does not establish that an AI interpretation is correct.

## Computational check

![Synthetic computational card showing printed quantities and calculation context](images/synthetic-computational-card.jpg)

The deliberately inconsistent statistic/p-value is fictional. The application shows assumptions and alternative explanations; the screenshot is not a real reporting-error finding.

## Investigation available alongside Evidence Cards

![Shared investigation controls with an unsent fictional question](images/synthetic-investigation.jpg)

The question was typed but not sent. No inference was performed. Academic Chat answer/evidence-check output and manuscript-interrogation answer screenshots are deferred: no suitable existing public demonstration answer was identified, and no new inference was undertaken solely for documentation. The current screenshots must not be presented as live-model answer examples.

## Distribution review

All four JPEGs were visually inspected. They show only synthetic filenames, fixture content and loopback UI. No private manuscripts, comments, paths, credentials or author images are included. JPEG metadata was inspected; no EXIF/GPS or private metadata was found. Text is embedded in the image rather than copied from a publication. These project-authored demonstration images are distributed under the application's Apache-2.0 documentation licence. Sources cited in methodological notes are not embedded or redistributed.
