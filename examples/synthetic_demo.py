#!/usr/bin/env python3
"""Actual UI demonstration using only pre-existing synthetic test fixtures.

Run from the checkout with the installed environment. No model inference;
all reviews/responses are synthetic. Temporary store removed on exit.
"""
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'tests')]
import fixtures as fx
import computational_checks as checks
import evidence_cards as cards
import review_store as store
import server


def forbidden(*args, **kwargs):
    raise RuntimeError('Inference is disabled in this synthetic demonstration.')


def main():
    import uvicorn
    with tempfile.TemporaryDirectory(prefix='amr-synthetic-demo-') as folder:
        os.environ['QWEN_REVIEW_STORE'] = folder
        os.environ['LLAMA_SERVER_MODE'] = 'external'
        os.environ['LLAMA_SERVER_URL'] = 'http://127.0.0.1:1'
        os.environ['AMR_LAUNCHER_INSTANCE'] = 'isolated'
        os.environ['QWEN_SHARED_LOCK_DIR'] = str(Path(folder) / 'locks')
        server._persist_sessions = True
        server.SERVER_PORT = 8094
        server.app.router.on_startup.clear()
        server.ensure_model = forbidden
        server.rp.generate = forbidden
        server.review_jobs.clear()
        text = fx.TEXT + '\n[Page 3]\nScores improved after training, t(28) = 2.10, p = 0.40, in the intervention group.'
        sources = {'synthetic-bench.pdf': text}
        data = fx.job(text=text, sources=sources, verification_sources=sources)
        data['source_verification']['computational_checks'] = checks.run_checks(sources)
        data['report'] = '# Demonstration — synthetic fixtures only\n\n' + data['report']
        pdf = Path(folder) / 'synthetic-bench.pdf'
        pdf.write_bytes(fx.pdf_bytes([fx.REFERENCE, fx.REPEATS, 'Scores improved after training, t(28) = 2.10, p = 0.40, in the intervention group.']))
        # Original documents are attached by the same public saved-review API contract.
        store.save_completed('abcdef123456', data, cards=cards.build_cards(data['source_verification']['verification'], sources, (), data['source_verification']['computational_checks']),
                             manuscript_sha256=store.sha256_file(pdf), documents=[{
                                 'id':'d0', 'role':'primary', 'source_label':'synthetic-bench.pdf',
                                 'original_filename':'synthetic-bench.pdf', 'suffix':'.pdf',
                                 'media_type':'application/pdf', 'sha256':store.sha256_file(pdf),
                                 'bytes':pdf.stat().st_size, 'path':str(pdf)}])
        print('Synthetic demonstration: http://127.0.0.1:8094/#review=abcdef123456&view=appraisal')
        uvicorn.run(server.app, host='127.0.0.1', port=8094)


if __name__ == '__main__':
    main()
