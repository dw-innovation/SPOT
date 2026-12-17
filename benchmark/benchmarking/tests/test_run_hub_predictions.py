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


# One-shot plan, session 1: the runner sends the user message of the NLP checkout it measures.
NLP_CHECKOUT = Path(os.getenv('LODESTAR_ROOT', Path(__file__).resolve().parents[3])) / 'kid2-spot-central-nlp-api'
INVENTED = ['chemists in Lisbon', 'bars or pubs in Graz', 'either a kiosk or a newsagent by the harbour',
            'about 20 benches or so on the promenade', 'more or less 1 km from the market square',
            'tram stops within 300 m of a museum', 'a cafe between the library and the town hall',
            'houses between 2 and 4 floors high in Turku', 'bridges over the canal in Leiden',
            'dentists in Porto and Braga', 'parks larger than 3 hectares in Uppsala',
            'a school with no playground within 200 m', 'the nearest pharmacy to the hotel',
            'Ресторани во Битола', 'カフェ in 札幌', 'quotes "double" and \'single\'', 'a tab\there',
            'line one\nline two', 'emoji 🍕 near 🚉', 'skate parks in Lyon or Nantes']


@unittest.skipUnless((NLP_CHECKOUT / 'app' / 'hints.py').exists(), 'no central NLP checkout with app/hints.py')
class TestMessageOfTheNlp(unittest.TestCase):
    def setUp(self):
        self.user_message = hub.nlp_user_message(NLP_CHECKOUT)
        self.module = importlib.import_module(self.user_message.__module__)
        self.saved = self.module.DETECTORS
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        os.environ.pop('NLP_HINTS', None)

    def tearDown(self):
        self.module.DETECTORS = self.saved
        self.env.stop()

    def test_twenty_invented_sentences(self):
        self.assertEqual(len(INVENTED), 20)

    def test_the_message_is_the_nlps_without_a_detector(self):
        for sentence in INVENTED:
            messages = hub.build_messages('P', sentence, user_message=self.user_message)
            self.assertEqual(messages[1]['content'], self.module.user_message(sentence))
            self.assertEqual(messages[1]['content'], hub.plain_message(sentence))

    def test_the_message_is_the_nlps_with_a_test_detector(self):
        import re
        self.module.DETECTORS = (self.module.Detector('test-or', re.compile(r'\bor\b'), 'Invented test note.',
                                                      unless=re.compile(r'\bor so\b|\bmore or less\b')),)
        noted = 0
        for sentence in INVENTED:
            content = hub.build_messages('P', sentence, user_message=self.user_message)[1]['content']
            self.assertEqual(content, self.module.user_message(sentence))
            noted += content != hub.plain_message(sentence)
        self.assertEqual(noted, 3)   # "bars or pubs", "either ... or", "Lyon or Nantes"; not the twins
        body = hub.build_body('m', 'P', 'bars or pubs in Graz', user_message=self.user_message)
        self.assertEqual(body['messages'][1]['content'],
                         'SENTENCE: bars or pubs in Graz\n\nNOTE: Invented test note.\n\nOUTPUT:')

    def test_nlp_hints_off_is_read_as_the_service_reads_it(self):
        import re
        self.module.DETECTORS = (self.module.Detector('test-or', re.compile(r'\bor\b'), 'Invented test note.'),)
        os.environ['NLP_HINTS'] = 'off'
        self.assertEqual(hub.build_messages('P', 'bars or pubs', user_message=self.user_message)[1]['content'],
                         hub.plain_message('bars or pubs'))


class TestNlpOption(unittest.TestCase):
    def test_a_checkout_without_hints_gets_the_plain_message(self):
        with TemporaryDirectory() as tmp:
            self.assertIs(hub.nlp_user_message(tmp), hub.plain_message)

    def test_the_checkouts_own_file_is_loaded(self):
        with TemporaryDirectory() as tmp:
            (Path(tmp) / 'app').mkdir()
            (Path(tmp) / 'app' / 'hints.py').write_text(
                'def user_message(sentence):\n    return "OWN " + sentence\n')
            self.assertEqual(hub.build_messages('P', 'x', user_message=hub.nlp_user_message(tmp))[1]['content'],
                             'OWN x')

    def test_main_with_nlp_reads_its_prompt_and_message(self):
        with TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / 'nlp' / 'app').mkdir(parents=True)
            (tmp / 'nlp' / 'data').mkdir()
            (tmp / 'nlp' / 'data' / 'prompt.txt').write_text('NLP PROMPT')
            (tmp / 'nlp' / 'app' / 'hints.py').write_text(
                'def user_message(sentence):\n    return "NOTED " + sentence\n')
            pd.DataFrame({'sentence': ['Cafes in Bonn'], 'YAML': ['a']}).to_excel(
                tmp / 'gold.xlsx', sheet_name='s1', index=False)
            sent = []

            def post(url, headers, json, timeout):
                sent.append(json['messages'])
                return answer('area: null\n')

            env = {'LLMHUB_KEY': 'k'}
            with mock.patch.dict(os.environ, env), mock.patch.object(hub.requests, 'post', post):
                code = hub.main(['--gold_file_path', str(tmp / 'gold.xlsx'), '--gold_sheet_name', 's1',
                                 '--nlp', str(tmp / 'nlp'), '--model', 'm', '--endpoint', 'https://hub.invalid',
                                 '--out_file_path', str(tmp / 'pred.jsonl')])
            self.assertEqual(code, 0)
            self.assertEqual(sent[0], [{'role': 'system', 'content': 'NLP PROMPT'},
                                       {'role': 'user', 'content': 'NOTED Cafes in Bonn'}])


class TestAbExportFolder(unittest.TestCase):
    def test_an_ab_export_is_what_the_runner_reads(self):
        import subprocess
        from spotbench import cli
        with TemporaryDirectory() as tmp:
            repo = Path(tmp) / 'nlp'
            (repo / 'app').mkdir(parents=True)
            (repo / 'data').mkdir()
            (repo / 'app' / 'hints.py').write_text("def user_message(s):\n    return 'v1 ' + s\n")
            (repo / 'data' / 'prompt.txt').write_text('PROMPT v1')
            git = ['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@invalid']
            subprocess.run(git + ['init', '-q'], check=True)
            subprocess.run(git + ['add', '.'], check=True)
            subprocess.run(git + ['commit', '-q', '-m', 'v1'], check=True)
            (repo / 'app' / 'hints.py').write_text("def user_message(s):\n    return 'v2 ' + s\n")
            out = Path(tmp) / 'before'
            cli.ab_export(repo, 'HEAD', out)
            messages = hub.build_messages(hub.nlp_prompt_file(out).read_text(), 'cafes',
                                          user_message=hub.nlp_user_message(out))
            self.assertEqual(messages, [{'role': 'system', 'content': 'PROMPT v1'},
                                        {'role': 'user', 'content': 'v1 cafes'}])
            self.assertEqual(hub.nlp_user_message(repo)('cafes'), 'v2 cafes')
