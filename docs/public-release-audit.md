# Public-release sanitisation audit — 1 December 2026

Scope: tracked public files and every proposed addition, including the rewritten README, retained technical guide, resources, example script, four JPEG screenshots, configuration templates, source, tests, scripts, third-party notices and embedded metadata. The explicit [transfer inventory](release-file-inventory.json) accompanies the candidate. This records the reviewed release candidate.

## Repository and publication boundary

The existing public checkout began clean on `main` at `1969ac489a5a88489028a7d69295bc99e16863f7`. Its configured remote is [Tony-Myers/academic-manuscript-reviewer](https://github.com/Tony-Myers/academic-manuscript-reviewer). Read-only remote inspection confirmed `main` and existing annotated tags `v0.1.0` and `v0.1.1`; the current main commit matches the local remote-tracking ref. All three local history commits are reachable from the existing remote main. No private history is imported or existing history rewritten; the release commit contains only inventoried public files. The remote configuration is unchanged.

The existing read-only `scripts/release_check.py --history` scanned the original 340 publishable files and 125 unique non-exempt history blobs across three commits, with zero pattern findings. It was repeated on the candidate additions. The final private release report records the final file count and output. The checker deliberately exempts bundled vendor/third-party content patterns; those assets were checked for unchanged hashes/licence inventory separately. No sensitive history finding was identified. Pattern scans cannot prove that arbitrary confidential prose or every possible secret is absent.

No development repository history, private reviews, manuscripts, inspection stores, evaluation results, assessor packages, blinding keys, local configuration, runtime records, model weights or private screenshots were transferred. Experimental whole-manuscript comparison runners and backup source files are excluded. The application's use of an ignored `local_results/` runtime directory is code, not distributed runtime contents.

## Source, tests and resource review

Transfers are explicitly inventoried. The public tree was not replaced recursively. Existing public Academic Chat/reconciliation prompts, model-identity implementation, curated notes, licence/notices, configuration template and fake-server executable safeguards were preserved. Public launcher defaults remain unchanged. Public numbered-item/title parsing and the original verifier's location flag in provenance are retained alongside current authentication checks; these are compatibility merges, not new capabilities.

Private saved-manuscript tests/discovery paths and inspection-store identities are not distributed. Their synthetic calculation, navigation, fingerprint and decision counterparts remain. New localisation wording uses an invented scanner rather than a manuscript passage. Every existing named public test is retained; fixture origins and exclusions are explicit in [test provenance](../tests/PROVENANCE.md).

The methodological content of all 35 notes and their licence is retained. The only final reference correction is a PubMed bibliographic URL and identity-check qualification for the existing Atkinson–Batterham citation; other notes remain byte-identical. They identify their original author/AI-assisted provenance and cite sources as summaries. Structural inspection of blockquotes found illustrative statements and note-authored guidance, not a bundled article/book. No publisher tables, figures, manuscript PDFs or unauthorised full-text copies are added. This audit is not a complete plagiarism comparison against all 272 referenced DOI sources; any unrecognised reproduction concern still requires rights review.

All original third-party assets and notices remain unchanged, including PDF.js and the Liberation font source/licences. The demonstration PDF is generated into a temporary store from fictional test text and is not a publication copy. No redistribution right is claimed for referenced sources or user manuscripts.

## Reference/link audit

The [machine-readable link audit](reference-link-audit.json) records each address, referring file/line, HTTP result and the limit of the check. **300 distinct addresses/DOI endpoints** were attempted: 116 returned a reachable endpoint, 182 remained unresolved (178 HTTP 403, three HTTP 503 and one HTTP 404), and two documented loopback addresses were deliberately not requested. A successful response establishes reachability only, not bibliographic correctness, availability to the application's retriever, licence permission or support for a claim. The first attempt used an interpreter with a certificate-store problem and is not evidence about the links; the reported results come from the release environment with certificate verification enabled.

The earlier DOI endpoint 404 is `10.1055/s-0032-1316355`, in *Allometric Scaling and Ratio Standards*. Final targeted checking confirmed the original authors, title, journal, 2012 date, volume 33(7), pages 505–506 and DOI against NCBI PubMed PMID 22760546. The reference and DOI are retained, with the [PubMed bibliographic record](https://pubmed.ncbi.nlm.nih.gov/22760546/) as an alternative route. The DOI endpoint was not re-audited and is not claimed to resolve. Full-text availability and evidential support remain unestablished. No substitute reference or DOI was invented. The 403/503 endpoints are not described as verified or broken. Retry manually or through publisher/registry metadata before relying on them. References without URLs and non-DOI books were inspected as bibliography, not independently reverified against full texts in this release task.

No institutional-proxy, user-authenticated, credential-bearing, private-cloud or paywall-circumvention link was identified in the reviewed documentation/resources. Legitimate publisher/DOI links, including paywalled references, are retained. Public repository and author-hosted access links are not permission to mirror their files. In particular the [Bayesian Data Analysis author's page](https://sites.stat.columbia.edu/gelman/book/) explicitly offers its electronic edition for non-commercial download: the link is retained but the book is not bundled or relicensed. The [What If author page](https://miguelhernan.org/whatifbook), institutional repositories and arXiv are retained as access destinations; their material is not redistributed here.

## Documentation, images and citation metadata

The README's claims were checked against the [implementation checklist](feature-matrix.md). Detailed technical material is retained in a linked guide. Installation commands were exercised in a fresh environment, and local Markdown file/anchor links were checked. Software regression and scientific validation are explicitly distinguished.

The four actual-UI screenshots use only existing synthetic fixtures and have no EXIF/GPS metadata. They were visually inspected for private filenames, paths, comments and source images. Their [provenance and limits](demonstrations.md) are included. No new inference was used to generate screenshots; manuscript-answer and Academic Chat answer screenshots are explicitly deferred.

No `CITATION.cff` existed. The new file uses Tony Myers from existing NOTICE/licensing, the verified repository remote, Apache-2.0 for the software and version `0.2.0-rc.1`. It omits an unverified DOI, ORCID, contact address and publication date. YAML syntax/required metadata were parsed. Reviewer notes remain separately CC BY 4.0; the software citation does not relicense cited publications.

## Remaining review points

Unresolved source endpoints (including the earlier DOI endpoint 404 for a now bibliographically confirmed reference), optional browser-PDF test skips and unvalidated live-model/cross-platform behaviour are disclosed limitations. No sensitive-history blocker was found. The owner authorised local release finalisation and will publish manually. Recheck the exact candidate inventory before publication. Any later edit requires its own scan.


### Final targeted correction

The comprehensive 300-address audit above is the earlier snapshot and was not repeated. One alternative PubMed bibliographic route was added in the final task; the machine-readable audit distinguishes that identity confirmation from the earlier failed DOI retrieval, source accessibility and evidential support. Final documentation, citation, inventory, screenshot-provenance and history checks were repeated without new inference.
