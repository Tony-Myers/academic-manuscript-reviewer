"""
Thinking-off requests reach every family whose template honours
enable_thinking (Qwen and Gemma), without giving other families Qwen sampling
or reasoning effort; and a reply that is all reasoning is reported as an
incomplete answer, not as an unavailable model. No live model is used.
"""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
import llm_backend as backend  # noqa: E402
import review_configuration as config  # noqa: E402

REPLY = {'choices': [{'message': {'content': 'Synthetic answer'}, 'finish_reason': 'stop'}]}


def sent_payload(model_name, enable_thinking):
    model = backend.LlamaServerModel(model_name, 'http://unused.invalid')
    with patch.object(model, '_post_json', return_value=REPLY) as post:
        model.complete([{'role': 'user', 'content': 'Synthetic'}], 50, backend.Sampler(), enable_thinking)
    return post.call_args.args[1]


class Payloads(unittest.TestCase):
    def test_gemma_thinking_off_sends_only_the_off_switch(self):
        sent = sent_payload('gemma-4-26B-A4B-it-Q8_0.gguf', False)
        self.assertEqual(sent['chat_template_kwargs'], {'enable_thinking': False})
        for key in ('temperature', 'top_p', 'top_k', 'min_p', 'presence_penalty'):
            self.assertNotIn(key, sent)

    def test_gemma_thinking_on_keeps_the_template_default(self):
        self.assertNotIn('chat_template_kwargs', sent_payload('gemma-4-26B-A4B-it-Q8_0.gguf', True))

    def test_qwen_is_unchanged(self):
        self.assertEqual(sent_payload('Qwen3.8-27B-UD-Q4_K_XL.gguf', False)['chat_template_kwargs'],
                         {'enable_thinking': False})
        with patch.object(backend, 'reasoning_effort', return_value='medium'):
            on = sent_payload('Qwen3.8-27B-UD-Q4_K_XL.gguf', True)['chat_template_kwargs']
        self.assertEqual(on, {'enable_thinking': True, 'reasoning_effort': 'medium'})

    def test_unconfirmed_families_receive_no_template_arguments(self):
        for thinking in (False, True):
            self.assertNotIn('chat_template_kwargs', sent_payload('mistral-small-synthetic.gguf', thinking))

    def test_review_configuration_is_unchanged_for_gemma(self):
        profile = config.model_profile('gemma-4-26B-A4B-it-Q8_0.gguf')
        self.assertFalse(profile['reasoning_controls'])
        self.assertTrue(profile['thinking_switch'])
        result = config.resolve(pathway='integrated', model='gemma-4-26B-A4B-it-Q8_0.gguf')
        self.assertFalse(result['reasoning_controls_available'])

    def test_a_server_that_rejects_template_arguments_is_retried_without_them(self):
        model = backend.LlamaServerModel('gemma-4-26B-A4B-it-Q8_0.gguf', 'http://unused.invalid')
        calls = []

        def post(path, payload):
            calls.append(dict(payload))
            if 'chat_template_kwargs' in payload:
                raise backend.BackendError('HTTP 400 synthetic rejection')
            return REPLY
        with patch.object(model, '_post_json', side_effect=post):
            model.complete([{'role': 'user', 'content': 'Synthetic'}], 50, backend.Sampler(), False)
        self.assertEqual(len(calls), 2)
        self.assertNotIn('chat_template_kwargs', calls[1])
        self.assertFalse(model.supports_template_kwargs)


class ReasoningOnlyReply(unittest.TestCase):
    def test_reasoning_only_reply_raises_a_specific_backend_error(self):
        with self.assertRaises(backend.ReasoningBudgetExhausted) as caught:
            backend._reject_if_reasoning_ate_the_answer('', 9000, 2400)
        self.assertIsInstance(caught.exception, backend.BackendError)

    def test_academic_chat_reports_it_as_incomplete_not_unavailable(self):
        import server
        from fastapi.testclient import TestClient
        error = backend.ReasoningBudgetExhausted('The model spent its entire 2400-token budget on reasoning.')
        with patch.object(server, 'ensure_model', return_value=None), \
                patch.object(server.academic_chat, 'generate_academic_draft', side_effect=error), \
                TestClient(server.app) as client:
            reply = client.post('/api/chat/academic/draft', json={'question': 'Synthetic question?'})
        self.assertEqual(reply.status_code, 502)
        self.assertIn('answer incomplete', reply.json()['error'])
        self.assertNotIn('unavailable', reply.json()['error'])

    def test_other_backend_errors_still_report_unavailable(self):
        import server
        from fastapi.testclient import TestClient
        with patch.object(server, 'ensure_model', return_value=None), \
                patch.object(server.academic_chat, 'generate_academic_draft',
                             side_effect=backend.BackendError('connection refused (synthetic)')), \
                TestClient(server.app) as client:
            reply = client.post('/api/chat/academic/draft', json={'question': 'Synthetic question?'})
        self.assertEqual(reply.json()['error'], 'Academic Chat local model unavailable.')


if __name__ == '__main__':
    unittest.main()
