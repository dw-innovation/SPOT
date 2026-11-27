import importlib
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import pandas as pd

from benchmarking import run_hub_predictions as hub

'''Run python -m pytest benchmarking/tests/test_run_hub_predictions.py (from the repository root).

INF14: the benchmark could only call a Hugging Face endpoint, not the model production uses
through the LLM hub, and the production prompt was an undefined name.'''


class FakeResponse:
    def __init__(self, status_code, payload=None, text=''):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        return self._payload


def answer(content, prompt_tokens=100, completion_tokens=20):
    return FakeResponse(200, {'choices': [{'message': {'content': content}}],
                              'usage': {'prompt_tokens': prompt_tokens, 'completion_tokens': completion_tokens}})


class TestRequest(unittest.TestCase):
    def test_messages_are_the_nlp_apis(self):
        # kid2-spot-central-nlp-api app/llmhub_inference.py: SystemMessage(prompt) and
        # HumanMessage(f"SENTENCE: {sentence}\n\nOUTPUT:") with the sentence as written (NLP14).
        messages = hub.build_messages('PROMPT', 'Cafes near a Park in Bonn')
        self.assertEqual(messages, [
            {'role': 'system', 'content': 'PROMPT'},
            {'role': 'user', 'content': 'SENTENCE: Cafes near a Park in Bonn\n\nOUTPUT:'},
        ])

    def test_lowercase_sends_it_as_the_nlp_api_did_before(self):
        messages = hub.build_messages('PROMPT', 'Cafes near a Park in Bonn', lowercase=True)
        self.assertEqual(messages[1]['content'], 'SENTENCE: cafes near a park in bonn\n\nOUTPUT:')
        body = hub.build_body('m', 'PROMPT', 'İstanbul', lowercase=False)
        self.assertEqual(body['messages'][1]['content'], 'SENTENCE: İstanbul\n\nOUTPUT:')

    def test_body_asks_for_a_fresh_answer_by_default(self):
        body = hub.build_body('some-model', 'PROMPT', 'x')
        self.assertEqual(body['model'], 'some-model')
        self.assertEqual(body['temperature'], 0)
        self.assertEqual(body['max_tokens'], 10000)
        self.assertEqual(body['cache'], {'no-cache': True})
        self.assertNotIn('cache', hub.build_body('some-model', 'PROMPT', 'x', cache=True))

    def test_predict_posts_to_chat_completions(self):
        calls = []

        def post(url, headers, json, timeout):
            calls.append((url, headers, json))
            return answer('area:\n  type: bbox\n')

        row = hub.predict('Cafes', post=post, endpoint='https://hub.invalid/openai/', key='k',
                          model='m', system_prompt='P')
        self.assertEqual(calls[0][0], 'https://hub.invalid/openai/chat/completions')
        self.assertEqual(calls[0][1]['Authorization'], 'Bearer k')
        self.assertEqual(row['sentence'], 'Cafes')
        self.assertEqual(row['model_result'], 'area:\n  type: bbox\n')
        self.assertEqual(row['usage']['prompt_tokens'], 100)
        self.assertIsNone(row['error'])

    def test_retry_then_error_row(self):
        responses = [FakeResponse(500, text='busy'), answer('ok')]
        row = hub.predict('x', post=lambda *a, **k: responses.pop(0), endpoint='e', key='k', model='m',
                          system_prompt='P', retries=1, pause=0)
        self.assertEqual(row['model_result'], 'ok')
        self.assertEqual(row['attempts'], 2)

        row = hub.predict('x', post=lambda *a, **k: FakeResponse(503, text='down'), endpoint='e', key='k',
                          model='m', system_prompt='P', retries=1, pause=0)
        self.assertEqual(row['model_result'], '')
        self.assertIn('HTTP 503', row['error'])


class TestRun(unittest.TestCase):
    def test_order_is_kept_with_several_workers(self):
        def post(url, headers, json, timeout):
            return answer(json['messages'][1]['content'])

        sentences = [f'sentence {i}' for i in range(20)]
        rows = hub.run(sentences, workers=5, post=post, endpoint='e', key='k', model='m', system_prompt='P')
        self.assertEqual([row['sentence'] for row in rows], sentences)
        self.assertEqual(rows[7]['model_result'], 'SENTENCE: sentence 7\n\nOUTPUT:')

    def test_main_writes_what_the_scorer_reads(self):
        with TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            pd.DataFrame({'sentence': ['Cafes in Bonn ', 'Bars in Köln'], 'YAML': ['a', 'b']}).to_excel(
                tmp / 'gold.xlsx', sheet_name='s1', index=False)
            (tmp / 'prompt.txt').write_text('PROMPT')
            env = {'LLMHUB_KEY': 'k', 'LLMHUB_ENDPOINT': 'https://hub.invalid', 'LLMHUB_MODEL': 'm'}
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(hub.requests, 'post', lambda *a, **k: answer('area:\n  type: bbox\n')):
                code = hub.main(['--gold_file_path', str(tmp / 'gold.xlsx'), '--gold_sheet_name', 's1',
                                 '--prompt_file', str(tmp / 'prompt.txt'),
                                 '--model', 'm', '--endpoint', 'https://hub.invalid',
                                 '--out_file_path', str(tmp / 'pred.jsonl')])
            self.assertEqual(code, 0)
            # evaluate_results.py reads the file with pandas and compares the sentences
            predictions = pd.read_json(tmp / 'pred.jsonl', lines=True).to_dict(orient='records')
            self.assertEqual([p['sentence'].strip().lower() for p in predictions], ['cafes in bonn', 'bars in köln'])
            self.assertEqual(predictions[0]['model_result'], 'area:\n  type: bbox\n')
            summary = json.loads((tmp / 'pred.summary.json').read_text())
            self.assertEqual(summary['calls'], 2)
            self.assertEqual(summary['prompt_tokens'], 200)
            self.assertEqual(summary['errors'], 0)


class TestRemotePredictionsPrompt(unittest.TestCase):
    def test_production_prompt_is_read(self):
        with TemporaryDirectory() as tmp:
            prod = Path(tmp) / 'prod.txt'
            prod.write_text('PRODUCTION PROMPT')
            with mock.patch.dict(os.environ, {'PROMPT_FILE_PROD': str(prod)}):
                os.environ.pop('PROMPT_FILE_DEV', None)
                import benchmarking.run_remote_predictions as remote
                remote = importlib.reload(remote)
                self.assertEqual(remote.load_prompt('production'), 'PRODUCTION PROMPT')


if __name__ == '__main__':
    unittest.main()
