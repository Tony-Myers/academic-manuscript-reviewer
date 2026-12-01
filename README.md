# Academic Manuscript Reviewer

**Inspect the evidence. Question the finding. Keep the judgement yours.**

Academic Manuscript Reviewer is a local reviewer-assistance application for researchers, peer reviewers and journal editors. It uses a compatible language model to identify manuscript strengths, potential concerns and questions, then helps you examine the evidence and decide what belongs in your review.

It is not an autonomous peer reviewer or an independently validated methodological authority. AI findings may be incorrect or incomplete. The human reviewer remains responsible for the final review.

Revision 4 is **0.2.0-rc.1**, a public release candidate (pre-release). See [release notes](RELEASE_NOTES.md) and [validation results](docs/release-validation.md).

## What makes it different?

Asking a general-purpose language model for a review can produce persuasive prose without an inspectable route from a finding to the manuscript. This application adds a structured reviewer workspace around generated appraisal: original findings, located passages, deterministic checks, explicit uncertainty and a separate record of your decisions.

You can keep the PDF beside the appraisal, inspect an Evidence Card, ask where the manuscript reports something, consult curated methodological guidance and revise or dismiss the original AI finding. The tools support questioning a finding, including the possibility that it is wrong. They do not establish that the finding is correct.

## Key features

- **Local manuscript appraisal:** a compatible model runs through your configured backend, with model selection, Thinking/Instruct options and reasoning controls where supported.
- **Two appraisal pathways:** Established review examines the document in multiple stages; Integrated review uses a principal whole-manuscript appraisal with existing recovery and optional visual-processing requests.
- **Evidence inspection:** Critical Appraisal, AI-generated Evidence Cards, a Human Evidence Appendix and split-screen viewing of the stored original PDF.
- **Deterministic checks:** computational cards show reproducible calculations, assumptions and alternatives; documentary cards identify conflicts in printed quantities without a model judgement.
- **Investigation:** one manuscript/notes question panel is available from both Critical Appraisal and Evidence Cards. Academic Chat is a separate academic-reasoning workspace.
- **Reviewer control:** Retain, Revise or Dismiss a finding, write your own wording and export a reviewer summary or detailed audit. These decisions do not rewrite the generated appraisal.
- **Continuity and accountability:** reopen saved reviews without inference; preserve document identity and decision fingerprints; inspect execution records and optional Development-mode traces.

[View the synthetic screenshots and their provenance](docs/demonstrations.md).

![Synthetic evidence inspection alongside the original PDF](docs/images/synthetic-evidence-card.jpg)

*Actual interface; fictional fixture content, with no model inference.*

## Reviewer workflow

1. **Choose your evidence and settings.** Upload the manuscript and relevant supplements. Select the appraisal pathway, model and available reasoning/visual options. Check the effective configuration.
2. **Read the Critical Appraisal.** Examine the synopsis, strengths, concerns and verification prompts. Where observation accounting is incomplete, a separate *Appraisal completeness* notice reports the recorded counts and links to preliminary observations and the detailed audit. Preliminary observations are not necessarily distinct omitted issues.
3. **Inspect findings beside the manuscript.** Open an Evidence Card, read the located passages in context and use *Show in manuscript* where reliable highlighting is available. Page navigation remains available when a reliable highlight cannot be established.
4. **Investigate before deciding.** Ask the manuscript where something is reported, or ask the reviewer notes about relevant guidance. Use Academic Chat separately when you want generated academic reasoning and its checking tools.
5. **Make the review your own.** Retain, revise or dismiss each finding. A transparent description of a method or acknowledgement of a limitation does not itself show methodological appropriateness or adequate handling of its consequences.
6. **Save and export.** Keep the completed review, original documents and decisions locally. Export Markdown, JSON, reviewer summaries, detailed audit records or dedicated print pages for browser Print / Save as PDF. The final review remains your responsibility.

## Evidence Cards and verification

| Card or check | What it provides | What it does not establish |
| --- | --- | --- |
| AI-generated finding | Original strength, concern or question; manuscript passages; suggested checks and uncertainty | That the finding or interpretation is correct |
| Computational Evidence Card | Deterministic recalculation of supported printed quantities, with steps, assumptions and alternative explanations | Author error, validity of an analysis or participant-level data accuracy |
| Documentary Evidence Card | A comparison of conflicting printed quantities, such as reversed interval bounds | Which value is correct or whether extraction changed it |
| Quotation location | A conservative match to extracted manuscript text, with PDF highlighting only when the PDF text also matches reliably | Truth, relevance or methodological correctness of the associated claim |

Computational coverage includes supported interval, statistic–p-value, explicit count/percentage, participant-accounting and percentage-change cases. The checks abstain where the context or stated assumptions are insufficient. Coverage is primarily prose; do not assume tables, citations or every statistical relationship were checked. A card may require human inspection even when its arithmetic is reproducible.

Exact quotations, separately located passages, possible supporting passages and evidence that could not be located are presented differently. A near match is not established support. An unsuccessful search is not proof that information is absent. Extraction and Vision transcription can alter numbers or symbols; check important values against the original PDF.

Saved reviews reopen without rerunning their appraisals. Historical reviews do not automatically gain new computational checks. Original reports, older print/Markdown wording and reviewer decisions are preserved. See [saved reviews and exports](docs/technical-guide.md#reviews-completed-with-earlier-versions).

## Investigating findings: three distinct modes

| Mode | Evidence available to it | Intended use |
| --- | --- | --- |
| **This manuscript** | The review's extracted manuscript and supplied supplements, with documentary quotation checks | Locate what the authors report. It is not methodological judgement and does not use outside information. |
| **Reviewer notes** | Curated guidance in `resources/reviewer_notes/`; it has not read the manuscript | Explore methodological guidance. It must not claim what the authors did. |
| **Academic Chat** | Generated academic reasoning, with separately presented methodological and optional reference/source checks | Discuss academic questions while examining the limits and conflicts exposed by the checks. |

The existing manuscript/notes investigation component is shared between appraisal and cards. Its typed question and answer log persist while switching tabs within the currently open review. Reloading, closing or opening another review resets that session state. Opening it does not change Retain/Revise/Dismiss decisions.

## Academic Chat and methodological resources

Academic Chat was developed around statistical guidance, rather than comprehensive manuscript-specific methodological appraisal. It can generate a structured academic answer and expose checks and unresolved issues, while keeping several different activities distinct:

- **Methodological consistency checking** compares claims with retrieved local guidance. It may identify conflicts in generated reasoning, but is itself AI-based checking, not independent verification.
- **Bibliographic identity verification** checks reference metadata using services such as Crossref and OpenAlex. Establishing that a publication exists does not establish that it supports a claim.
- **Public-source discovery and retrieval** attempts to obtain accessible source material. A reference can be legitimate while its full text is unavailable to the application.
- **Claim-level source assessment** compares a claim with located source evidence, with access, extraction and model-assessment limits. An inaccessible source or failed retrieval is not evidence that the claim is false.

The 35 [curated methodological notes](resources/reviewer_notes/) cover areas including study design, estimation, Bayesian reasoning, multiplicity, equivalence, measurement, missing data and modelling. They are authored/AI-assisted summaries with bibliographic references, not redistributed copies of those publications. Guidance retrieval can miss the most relevant material; the collection and its checking layer have not been independently validated as a methodological authority. See [resource provenance and licence](resources/reviewer_notes/LICENCE.md).

Legitimate references to paywalled publications remain useful. Neither a reference in the notes nor a working DOI means the application has read or assessed the source. Source access must respect the publisher's or author's terms; the application does not grant redistribution rights.

## Confidentiality and local processing

Manuscript appraisal is local **when the app and configured model backend are on your own computer**. Keep both bound to loopback. The application has no authentication and should not be exposed directly to another network.

Optional Academic Chat reference verification, public-source discovery and retrieval can contact Crossref, OpenAlex and source websites. Local inference does not make every feature network-free. Remote backends change the data boundary: review your configuration and confidentiality obligations before sending material.

Before using the application with a confidential manuscript, check the relevant journal, publisher or institutional policy on AI-assisted peer review. Local processing reduces external disclosure risks but does not override applicable confidentiality obligations or restrictions on AI use.

Saved manuscripts, reviews, decisions, logs, execution records and Development-mode traces can contain confidential material. Keep them outside shared/public folders and back them up appropriately. Development mode retains additional diagnostic detail; it is not a different scientific validation standard. `.gitignore` helps avoid accidental publication but is not a confidentiality control. See [data and network boundaries](docs/technical-guide.md#data-and-network-boundary).

## Quick start

The launchers use Bash and Unix process tools. The current candidate is regression-tested on macOS; earlier Linux results are historical. Windows launchers are not supported. You need Python 3.10 or newer, a separately installed compatible llama.cpp `llama-server`, and a model that fits your hardware. No model weights are included.

```bash
git clone https://github.com/Tony-Myers/academic-manuscript-reviewer.git
cd academic-manuscript-reviewer
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/check_install.py
cp local.env.example local.env
```

Edit `local.env` to name your own GGUF file and `llama-server` executable. Then start the service:

```bash
./scripts/qwen_service.sh start --no-open
./scripts/qwen_service.sh status
```

Open the local application address reported by `status` (normally `http://127.0.0.1:8090` with this launcher). To stop it, use `./scripts/qwen_service.sh stop`. Use `restart-app` to reload application code without reloading the model. External-server mode connects to a server you start yourself and leaves its lifecycle to you.

For optional Vision page rendering, install `requirements-vision.txt`. For offline software tests, install `requirements-test.txt`; Node.js is needed for the JavaScript contracts. Detailed [installation, configuration and troubleshooting](docs/technical-guide.md) are preserved, including missing-store handling, server identity, aliases and external-mode setup. The optional native macOS launcher has [separate instructions](docs/launcher.md).

## Models and hardware

Compatibility depends on the actual model, server build, chat template and available memory; a loaded model is not proof of appraisal quality. GGUF/llama-server is the main public installation route. MLX/direct-backend options exist but are not validated by this release-preparation run.

The existing public launcher default remains the Qwen 27B alias; direct Python review retains its existing Flash-Next default. Configure an explicit model for your installation. The application checks expected versus served checkpoint identity in the review API; missing or conflicting identity can stop a review. Reasoning controls and Vision require support in the served model/template and, for Vision, a compatible projector.

Integrated appraisal is constrained by the complete manuscript/supplements, prompt, chat template, answer reserve and reasoning budget. Eligibility may be confirmed, provisional, ineligible or undetermined, and distinguishes exact tokenizer counts from conservative estimates. Vision can increase the input requirement. Eligibility is information for your choice: it does not silently switch pathways or guarantee a complete or accurate appraisal. The default pathway remains Established review.

## Limitations and evaluation

AI findings, strengths, interpretations and suggested checks can be wrong or incomplete. Reporting transparency is not methodological appropriateness. Quotation location is not interpretation verification. Deterministic calculations depend on the reported quantities and stated assumptions. Vision output needs inspection. Local-guidance consistency is not independent external verification; bibliographic identity is not claim support; source assessment may be restricted by access and retrieval.

**Software regression testing is not scientific validation of methodological accuracy.** The release tests check implemented contracts using synthetic documents, mocked responses and temporary stores. They do not establish sensitivity, false-positive rates, reliability across disciplines or superiority over human reviewers. No new inference or methodological experiments were performed for this release documentation. Exact test results, platform evidence and unresolved checks are in [release validation](docs/release-validation.md).

The human reviewer should compare important findings with the manuscript, relevant guidance and, when needed, the actual external sources before using them in a review.

## Further documentation

- [Technical guide: installation, configuration, workflow, troubleshooting and exports](docs/technical-guide.md)
- [Native launcher and instance controls](docs/launcher.md)
- [Feature-to-implementation checklist](docs/feature-matrix.md)
- [Software validation and release limitations](docs/release-validation.md)
- [Public-release sanitisation and reference audit](docs/public-release-audit.md)
- [Synthetic demonstrations and screenshot provenance](docs/demonstrations.md)
- [Release notes](RELEASE_NOTES.md), [test/fixture provenance](tests/PROVENANCE.md) and [dependency inventory](DEPENDENCIES.md)

## Licensing and citation

Application code, tests and documentation are Copyright © 2026 Tony Myers, under [Apache License 2.0](LICENSE). Reviewer notes have their own [CC BY 4.0 licence and provenance](resources/reviewer_notes/LICENCE.md). Keep all [licensing information](LICENSING.md), [NOTICE](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.md) when redistributing. The cited books/articles, user manuscripts, language models and model servers are not relicensed by this project.

Use [CITATION.cff](CITATION.cff) to cite the software, recording the actual version used. The candidate citation is Tony Myers, *Academic Manuscript Reviewer*, version 0.2.0-rc.1, [source repository](https://github.com/Tony-Myers/academic-manuscript-reviewer). No software DOI or publication date is asserted in the citation metadata.
