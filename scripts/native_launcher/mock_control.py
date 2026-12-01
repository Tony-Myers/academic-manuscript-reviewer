"""
Mock lifecycle controller for testing the native control window without
touching any service. Same command-line shape and JSON as
app/reviewer_lifecycle.py; window fields come from the real
launcher_summary/launcher_models helpers. Nothing is started, stopped,
opened or downloaded; state lives in a temporary JSON file.

Scenarios (MOCK_SCENARIO): stopped-external (default), stopped-none,
stopped-owned, running-owned, running-owned-model, running-external-app,
port-occupied, status-error, isolated-not-ready. MOCK_FAIL_LOAD=1 makes a
switch fail after the previous model was stopped.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'app'))
import reviewer_lifecycle as lc  # noqa: E402

MODELS = '/synthetic/models'
QWEN = MODELS + '/Qwen3.8-Flash-Next-Q6_K.gguf'
QWEN27 = MODELS + '/Qwen3.6-27B-Q8_0-00001-of-00002.gguf'
GEMMA = MODELS + '/gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf'

SCENARIOS = {
    'stopped-external': dict(app=False, app_owned=False, model=QWEN, model_owned=False),
    'stopped-none': dict(app=False, app_owned=False, model=None, model_owned=False),
    'stopped-owned': dict(app=False, app_owned=False, model=QWEN, model_owned=True),
    'running-owned': dict(app=True, app_owned=True, model=QWEN, model_owned=False),
    'running-external-app': dict(app=True, app_owned=False, model=QWEN, model_owned=False),
    'port-occupied': dict(app=True, app_owned=False, model=QWEN, model_owned=False, unconfirmed=True),
    'status-error': dict(app=False, app_owned=False, model=QWEN, model_owned=False, status_error=True),
    'isolated-not-ready': dict(app=False, app_owned=False, model=None, model_owned=False),
    'running-owned-model': dict(app=True, app_owned=True, model=QWEN, model_owned=True),
}


class FakeController:
    def __init__(self, isolated, state=None):
        self.isolated = isolated
        self.url = 'http://127.0.0.1:8081'
        self.state = state or {}

    def model_management(self, requester=None, requester_detail=None, caller_pid=None):
        """The real decision, from facts read out of the mock state."""
        state = self.state
        instance = 'isolated' if self.isolated else 'normal'
        facts = {'url': self.url, 'local': True, 'reachable': bool(state.get('model')),
                 'healthy': bool(state.get('model')), 'model_path': state.get('model'),
                 'owner': 'controller' if state.get('model_owned') else None,
                 'connected': {instance: bool(state.get('app'))}, 'checkout': 'mock'}
        if requester and requester_detail is None and state.get('app'):
            requester_detail = {'checkout': 'mock', 'shared_model_coordination': True, 'model_url': self.url,
                                'busy': False, 'switching': False, 'pid': 1}
        return lc.decide_model_management(facts, self.isolated, requester, requester_detail, caller_pid)

    def app(self, dev=False):
        port = 8093 if self.isolated else (8092 if dev else 8091)
        store = '/synthetic/launcher-isolated/sessions' if self.isolated else '/synthetic/store'
        return {'kind': 'isolated' if self.isolated else 'normal', 'port': port, 'store': store,
                'url': f'http://127.0.0.1:{port}'}


def fail(message):
    print(message, file=sys.stderr)
    sys.exit(1)


def main(argv):
    command = argv[0] if argv else 'status'
    isolated = '--isolated' in argv
    scenario = os.environ.get('MOCK_SCENARIO', 'stopped-external')
    if scenario not in SCENARIOS:
        fail(f'Unknown mock scenario {scenario}.')
    path = Path(os.environ.get('MOCK_STATE') or Path(tempfile.gettempdir()) / f'reviewer-launcher-mock-{scenario}.json')
    state = json.loads(path.read_text()) if path.exists() else dict(SCENARIOS[scenario], opened=0, log=[])
    delay = float(os.environ.get('MOCK_DELAY', '2'))
    controller = FakeController(isolated, state)

    def option(name):
        return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None

    def save():
        state['log'].append(' '.join(argv))
        path.write_text(json.dumps(state, indent=2))

    def status():
        app = controller.app()
        result = {'model_url': controller.url, 'applications': [dict(
            instance=app['kind'], address=app['url'], running=state['app'], owned=state['app_owned'],
            confirmed=state['app'] and not state.get('unconfirmed'), busy=False if state['app'] and not state.get('unconfirmed') else None)]}
        result['model'] = dict(state='loaded and available' if state['model'] else 'not running',
                               owned=state['model_owned'], model=state['model'],
                               context=32768 if state['model'] else None,
                               vision=True if state['model'] == GEMMA else ('unconfirmed' if state['model'] else 'unconfirmed'))
        return result

    if command == 'status':
        if state.get('status_error'):
            fail('Mock: the status could not be read (simulated controller error).')
        result = status()
        result['launcher'] = lc.launcher_summary(controller, result)
        print(json.dumps(result, indent=2))
    elif command == 'models':
        catalogue = {'searched': [MODELS], 'models': [
            {'model': QWEN, 'label': 'Qwen3.8-Flash-Next-Q6_K', 'parts': 1, 'size_bytes': 24_100_000_000,
             'projector': '', 'vision_detail': 'No vision projector beside this model; it will be loaded for text only.',
             'projector_candidates': 0, 'discovery_state': 'files complete', 'compatibility': 'unconfirmed'},
            {'model': QWEN27, 'label': 'Qwen3.6-27B-Q8_0 (2 parts)', 'parts': 2, 'size_bytes': 28_700_000_000,
             'projector': '', 'vision_detail': 'No vision projector beside this model; it will be loaded for text only.',
             'projector_candidates': 0, 'discovery_state': 'files complete', 'compatibility': 'unconfirmed'},
            {'model': GEMMA, 'label': 'gemma-4-26B-A4B-it-UD-Q4_K_XL', 'parts': 1, 'size_bytes': 16_900_000_000,
             'projector': MODELS + '/mmproj-gemma-4-F16.gguf',
             'vision_detail': 'Vision projector found: mmproj-gemma-4-F16.gguf. Whether this model accepts images is confirmed only by the server.',
             'projector_candidates': 1, 'discovery_state': 'files complete', 'compatibility': 'unconfirmed'}],
            'excluded': [
                {'path': MODELS + '/nomic-embed-text-v1.5-Q8_0.gguf', 'label': 'nomic-embed-text-v1.5-Q8_0',
                 'reason': 'embedding-only model; unsuitable for manuscript appraisal'},
                {'path': MODELS + '/Llama-70B-Q4_K_M-00001-of-00003.gguf', 'label': 'Llama-70B-Q4_K_M',
                 'reason': 'incomplete: 1 of 3 parts missing'}]}
        print(json.dumps(lc.launcher_models(catalogue, state['model']), indent=2))
    elif command == 'start':
        time.sleep(delay)
        selected = option('--model')
        if state['app']:
            if state.get('unconfirmed'):
                fail('Application port is occupied by an unconfirmed process; it was left alone.')
            print(json.dumps({'address': controller.app()['url']}))
            return
        if isolated and (selected or not state['model']):
            fail('Isolated mode needs the existing external server ready on 8081; model loading and switching are disabled.')
        if selected and selected != state['model']:
            if state['model'] and not state['model_owned']:
                fail('A different externally managed model is running. It was left alone; select its loaded model or change it where it was started.')
            time.sleep(delay)
            state.update(model=selected, model_owned=True)
        elif not state['model']:
            fail('Select a local model, or connect to an already running model server.')
        state.update(app=True, app_owned=True)
        save()
        print(json.dumps({'address': controller.app()['url']}, indent=2))
    elif command == 'switch-model':
        permission = controller.model_management()
        if not permission['allowed'] and state['app'] and not isolated:
            permission = controller.model_management('normal')   # through the running reviewer
        if not permission['allowed']:
            fail(permission['reason'])
        selected = option('--model')
        if not selected:
            fail('Select the model to switch to.')
        if selected == state['model']:
            print(json.dumps({'model': selected, 'changed': False}))
            return
        time.sleep(delay)
        if os.environ.get('MOCK_FAIL_LOAD') == '1':
            state.update(model=None, model_owned=False)
            save()
            fail('Model could not load. Check logs/control-model.log for architecture, memory or projector errors; '
                 'no review was started. The previous model was stopped before loading began. '
                 'No model server is answering now, so no model is available until one is loaded.')
        state.update(model=selected, model_owned=True)
        save()
        print(json.dumps({'model': selected, 'changed': True}, indent=2))
    elif command == 'restart':
        time.sleep(delay / 2)
        if not (state['app'] and state['app_owned']):
            fail('Application was not started by this controller; it was left alone.')
        save()
        print(json.dumps({'address': controller.app()['url']}, indent=2))
    elif command == 'stop':
        time.sleep(delay / 2)
        if not state['app_owned']:
            if state['app']:
                fail('Application was not started by this controller; it was left alone.')
            return
        state.update(app=False, app_owned=False)
        save()
        print(json.dumps({'ok': True}))
    elif command == 'open':
        if not (state['app'] and not state.get('unconfirmed')):
            fail('This application is not confirmed ready; start it first.')
        state['opened'] += 1
        save()
        print(json.dumps({'ok': True}))
    elif command == 'unload':
        if isolated:
            fail('Model unload is disabled in isolated mode.')
        if not state['model_owned']:
            fail('No model server started by this launcher is running. Model servers started elsewhere are never stopped here.')
        if state['app']:
            fail('The normal reviewer application is still connected to the model server. Stop it first, or use Stop All. Nothing was stopped.')
        time.sleep(delay / 2)
        state.update(model=None, model_owned=False)
        save()
        print(json.dumps({'ok': True}))
    elif command == 'stop-all':
        if isolated:
            fail('The isolated test instance stops only its reviewer; the model server is never stopped from it.')
        if state['app'] and not state['app_owned']:
            fail('The reviewer on port 8091 was not started by this launcher; nothing was stopped.')
        time.sleep(delay / 2)
        steps = ['The reviewer has stopped.' if state['app'] else 'The reviewer was not running.']
        if state['model_owned']:
            steps.append('The AI model server has stopped and released its memory.')
            state.update(model=None, model_owned=False)
        else:
            steps.append('The AI model server is managed outside this launcher and was left running.'
                         if state['model'] else 'No AI model server was running.')
        state.update(app=False, app_owned=False)
        save()
        print(json.dumps({'message': ' '.join(steps)}))
    elif command == 'add-directory':
        if isolated:
            fail('Model configuration changes are disabled in isolated mode.')
        save()
        print(json.dumps({'ok': True}))
    else:
        fail(f'Mock: command {command} is not simulated.')


if __name__ == '__main__':
    main(sys.argv[1:])
