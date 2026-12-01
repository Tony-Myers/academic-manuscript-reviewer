# Revision 4 documentation-to-implementation checklist

Checked against this prepared candidate, not a future design. Source inspection and software contracts establish implementation presence, not scientific accuracy. Paths are repository-relative.

| README capability | Implemented in | Evidence / boundary |
| --- | --- | --- |
| Established appraisal | `app/server.py`, `app/review_pipeline.py` | Existing default; public source-policy and chunk-budget tests |
| Integrated appraisal | `app/integrated_appraisal.py` | Synthetic contract/presentation tests; context-limited, no live inference validation |
| Eligibility and tokenizer/estimate labels | `app/integrated_eligibility.py`, `app/token_budget.py`, `app/chat.html` | Four states, reserves, Vision uncertainty, no automatic switch |
| Model and reasoning options | `app/llm_backend.py`, `app/review_configuration.py`, `app/model_identity.py` | Mocked request/identity tests; actual model/template support remains necessary |
| Vision-assisted extraction | `app/review_pipeline.py`, `app/llm_backend.py` | Mocked image-request/status tests; transcription is not verification |
| Critical Appraisal and completeness | `app/chat.html`, `app/observation_accounting.py`, `app/server.py` | Dynamic final-stage counts, earlier warning qualification, original audit retained |
| AI Evidence Cards | `app/evidence_cards.py`, `app/source_verification.py` | Original finding preserved; roles/interpretations remain AI judgements |
| Computational and documentary cards | `app/computational_checks.py`, `app/evidence_cards.py` | Synthetic statistical safeguards; calculation/assumption/alternative fields and exports |
| PDF split view and exact highlighting | `app/document_viewer.html`, `passage_match/passage_match.js`, `app/passage_navigation.js` | Identity-bound navigation; exact synthetic highlight captured; no unrestricted fuzzy matching |
| Investigate from both tabs | `app/chat.html`, `app/manuscript_answer_presentation.py` | Single shared DOM node; in-session state contracts; no decision write |
| Manuscript-only questions | `app/review_pipeline.py:answer_manuscript_question`, `app/server.py` | Extracted manuscript/supplement sources, documentary checking; search failure is not absence |
| Notes-only questions | `app/server.py:answer_notes_question`, `app/reviewer_notes.py` | Local curated resources; no manuscript supplied |
| Academic Chat | `app/academic_chat.py`, `app/academic_orchestrator.py`, `app/chat.html` | Existing public implementation retained; no manuscript-specific expansion |
| Methodological consistency/conflicts | `app/academic_methodology.py`, `app/reviewer_notes.py` | AI-based use of retrieved local guidance, not independent validation |
| Bibliographic identity | `app/academic_tools.py` | Crossref/OpenAlex metadata lookup; existence differs from support |
| Discovery, retrieval and claim assessment | `app/academic_claims.py`, `app/academic_claim_assessor.py`, `app/academic_check_further.py` | Distinct retrieval/claim-support states; failed access is not disproof |
| Retain/Revise/Dismiss and saved reviews | `app/review_store.py`, `app/evidence_cards.py` | Public synthetic historical-store/fingerprint/decision round trips; no bulk new checks |
| Appendix, summary, audits and exports | `app/appendix_view.py`, `app/decisions_report.py`, `app/print_view.py`, `app/server.py` | Public Markdown/JSON/print endpoint and no-mutation tests; optional browser PDF tests can skip |
| Execution and Development mode | `app/server.py`, `app/review_configuration.py`, `app/llm_backend.py` | Saved requested/actual execution data and optional traces; private runtime data excluded |
| Network/data boundary | `app/academic_tools.py`, `app/academic_claims.py`, launch scripts | Loopback configuration; optional metadata/source checks access external services |

No README claim asserts model-quality measurement, independently verified methodological correctness or superiority over human reviewers. Reporting-transparency wording is a user-facing limitation and future observation, not a new appraisal prompt.
