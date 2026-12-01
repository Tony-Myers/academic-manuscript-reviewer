"""
Model-management permission and switching: one controller decision shared by
the browser and the native launcher. Synthetic facts, temporary folders and
mocked processes only; nothing is started, stopped or loaded.
"""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'app'))
import llm_backend as backend  # noqa: E402
import model_server as ms  # noqa: E402
import review_pipeline as rp  # noqa: E402
import reviewer_lifecycle as lc  # noqa: E402
import server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from test_model_switching import Base, Completed, URL  # noqa: E402

CHECKOUT = '/synthetic/checkout'
LOCAL = 'http://127.0.0.1:8081'


def facts(**changes):
    value = {'url': LOCAL, 'local': True, 'reachable': True, 'healthy': True,
             'model_path': '/m/alpha.gguf', 'owner': 'controller',
             'connected': {'normal': False, 'dev': False, 'isolated': False}, 'checkout': CHECKOUT}
    value.update(changes)
    return value


def detail(**changes):
    value = {'checkout': CHECKOUT, 'shared_model_coordination': True, 'model_url': LOCAL,
             'busy': False, 'switching': False, 'pid': 4321}
    value.update(changes)
    return value


def connected(**instances):
    value = {'normal': False, 'dev': False, 'isolated': False}
    value.update(instances)
    return value


decide = lc.decide_model_management


class SharedDecision(unittest.TestCase):
    """The launcher (requester None) and a browser page (requester normal) decide from the same function."""

    def test_refusals_independent_of_connections_are_identical_for_browser_and_launcher(self):
        cases = {
            'external': (facts(owner=None), lc.MSG_EXTERNAL),
            'remote': (facts(local=False), lc.MSG_REMOTE),
            'none': (facts(owner=None, reachable=False, healthy=False), lc.MSG_NONE),
            'loading': (facts(healthy=False), lc.MSG_LOADING),
        }
        for name, (fact, message) in cases.items():
            launcher = decide(fact)
            browser = decide(dict(fact, connected=connected(normal=True)), requester='normal', requester_detail=detail())
            self.assertFalse(launcher['allowed'], name)
            self.assertFalse(browser['allowed'], name)
            self.assertEqual(launcher['reason'], message, name)
            self.assertEqual(browser['reason'], launcher['reason'], name)
            self.assertEqual(browser['management'], launcher['management'], name)

    def test_owned_server_with_nothing_connected_is_switchable_by_the_launcher(self):
        result = decide(facts())
        self.assertTrue(result['allowed'])
        self.assertEqual(result['executor'], 'controller')
        self.assertEqual(result['management'], 'owned')

    def test_owned_server_is_switchable_in_place_by_the_only_connected_application(self):
        result = decide(facts(connected=connected(normal=True)), requester='normal', requester_detail=detail())
        self.assertTrue(result['allowed'])
        self.assertEqual(result['executor'], 'controller')

    def test_launcher_refuses_while_its_reviewer_is_connected_and_points_to_the_browser(self):
        result = decide(facts(connected=connected(normal=True)))
        self.assertFalse(result['allowed'])
        self.assertIn('Switch Model Server in its browser page', result['reason'])

    def test_browser_and_launcher_report_the_same_reason_through_their_real_code_paths(self):
        controller = lc.Controller(Path(tempfile.mkdtemp()), {'REVIEWER_STORE': '/synthetic/store'})
        fixed = facts(owner=None, checkout=str(controller.root))
        status = {'model_url': LOCAL, 'applications': [
            dict(instance='normal', address='http://127.0.0.1:8091', running=False, owned=False, confirmed=False, busy=None),
            dict(instance='dev', address='http://127.0.0.1:8092', running=False, owned=False, confirmed=False, busy=None)],
            'model': dict(state='loaded and available', owned=False, model='/m/alpha.gguf', context=32768, vision='unconfirmed')}
        with patch.object(lc.Controller, 'management_facts', return_value=fixed):
            window = lc.launcher_summary(controller, status)['switching']
            with patch.object(server, '_launcher_instance', return_value='normal'), \
                    patch.dict(os.environ, {'LLAMA_SERVER_URL': LOCAL}):
                page = server._restart_availability(ms.MODE_EXTERNAL)
        self.assertFalse(window['allowed'])
        self.assertFalse(page['available'])
        self.assertEqual(window['reason'], lc.MSG_EXTERNAL)
        self.assertEqual(page['reason'], window['reason'])


class Refusals(unittest.TestCase):
    def test_external_server_refusal_explains_what_is_required(self):
        result = decide(facts(owner=None))
        self.assertFalse(result['allowed'])
        self.assertEqual(result['management'], 'external')
        self.assertIn('externally managed', result['reason'])
        self.assertIn('stop that server where it was started', result['reason'])
        self.assertIn('the launcher will then own the model server', result['reason'])

    def test_isolated_profile_and_isolated_requester_are_refused_even_for_an_owned_server(self):
        self.assertEqual(decide(facts(), isolated=True)['reason'], lc.MSG_ISOLATED)
        self.assertEqual(decide(facts(connected=connected(isolated=True)), requester='isolated',
                                requester_detail=detail())['reason'], lc.MSG_ISOLATED)

    def test_active_review_or_model_work_is_refused(self):
        result = decide(facts(connected=connected(normal=True)), requester='normal', requester_detail=detail(busy=True))
        self.assertFalse(result['allowed'])
        self.assertEqual(result['reason'], lc.MSG_BUSY)

    def test_another_connected_application_is_refused_even_when_idle(self):
        for other, label in (('dev', 'development'), ('isolated', 'isolated test')):
            result = decide(facts(connected=connected(normal=True, **{other: True})), requester='normal',
                            requester_detail=detail())
            self.assertFalse(result['allowed'], other)
            self.assertIn(f'The {label} reviewer application is also connected', result['reason'])
            self.assertIn('even when idle', result['reason'])

    def test_application_without_coordination_is_refused(self):
        for bad in (None, detail(shared_model_coordination=False), detail(checkout='/elsewhere')):
            result = decide(facts(connected=connected(normal=True)), requester='normal', requester_detail=bad)
            self.assertEqual(result['reason'], lc.MSG_UNCOORDINATED)

    def test_different_model_address_and_concurrent_switch_are_refused(self):
        self.assertEqual(decide(facts(connected=connected(normal=True)), requester='normal',
                                requester_detail=detail(model_url='http://127.0.0.1:9999'))['reason'], lc.MSG_URL)
        busy = detail(switching=True, pid=1)
        self.assertEqual(decide(facts(connected=connected(normal=True)), requester='normal',
                                requester_detail=busy, caller_pid=2)['reason'], lc.MSG_SWITCHING)
        self.assertTrue(decide(facts(connected=connected(normal=True)), requester='normal',
                               requester_detail=busy, caller_pid=1)['allowed'])

    def test_unrecognised_or_stopped_requester_is_refused(self):
        self.assertEqual(decide(facts(), requester='unknown')['reason'], lc.MSG_UNKNOWN_REQUESTER)
        self.assertEqual(decide(facts(), requester='normal', requester_detail=detail())['reason'],
                         lc.MSG_REQUESTER_STOPPED)

    def test_service_owned_server_is_not_switched_by_the_launcher(self):
        result = decide(facts(owner='service'))
        self.assertFalse(result['allowed'])
        self.assertEqual(result['reason'], lc.MSG_SERVICE)
        browser = decide(facts(owner='service', connected=connected(normal=True)), requester='normal',
                         requester_detail=detail())
        self.assertTrue(browser['allowed'])
        self.assertEqual(browser['executor'], 'service')


class Ownership(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.controller = lc.Controller(self.root, {'REVIEWER_STORE': str(self.root)})
        self.identity = {'pid': 777, 'lstart': 'synthetic', 'comm': 'llama-server',
                         'command': 'llama-server --model /m/alpha.gguf --host 127.0.0.1 --port 8081 --jinja'}

    def write(self, name, record):
        (self.root / 'run').mkdir(exist_ok=True)
        (self.root / 'run' / name).write_text(json.dumps(record))

    def test_controller_record_with_matching_identity_and_port_is_owned(self):
        self.write('control-model.json', {'root': str(self.root), 'identity': self.identity})
        with patch.object(lc, 'process_identity', return_value=self.identity):
            self.assertEqual(self.controller.server_owner(), 'controller')

    def test_changed_identity_other_port_or_other_checkout_is_not_owned(self):
        self.write('control-model.json', {'root': str(self.root), 'identity': self.identity})
        with patch.object(lc, 'process_identity', return_value=dict(self.identity, lstart='reused pid')):
            self.assertIsNone(self.controller.server_owner())
        other_port = dict(self.identity, command=self.identity['command'].replace('8081', '8099'))
        self.write('control-model.json', {'root': str(self.root), 'identity': other_port})
        with patch.object(lc, 'process_identity', return_value=other_port):
            self.assertIsNone(self.controller.server_owner())
        self.write('control-model.json', {'root': '/another/checkout', 'identity': self.identity})
        with patch.object(lc, 'process_identity', return_value=self.identity):
            self.assertIsNone(self.controller.server_owner())

    def test_service_server_needs_a_guard_record_not_only_a_pid_file(self):
        self.write('llama-server.pid', 777)
        with patch.object(lc, 'process_identity', return_value=self.identity):
            self.assertIsNone(self.controller.server_owner())
            self.write('guard-process-777.json', {'root': str(self.root), 'identity': self.identity, 'kind': 'llama-server'})
            self.assertEqual(self.controller.server_owner(), 'service')

    def test_isolated_controller_never_reports_ownership(self):
        self.write('control-model.json', {'root': str(self.root), 'identity': self.identity})
        isolated = lc.Controller(self.root, {}, isolated=True)
        with patch.object(lc, 'process_identity', return_value=self.identity):
            self.assertIsNone(isolated.server_owner())

    def test_external_server_is_reported_external_and_switch_touches_no_process(self):
        with patch.object(self.controller, 'management_facts', return_value=facts(owner=None, checkout=str(self.root))), \
                patch.object(lc, 'Lease'), patch.object(lc, 'terminate_owned') as stop, \
                patch.object(self.controller, 'spawn') as spawn:
            with self.assertRaisesRegex(lc.ControlError, 'externally managed'):
                self.controller.switch_model('/m/beta.gguf')
        stop.assert_not_called(); spawn.assert_not_called()

    def test_isolated_switch_is_refused_before_any_check(self):
        isolated = lc.Controller(self.root, {}, isolated=True)
        with patch.object(lc, 'Lease') as lease, patch.object(lc, 'terminate_owned') as stop:
            self.assertRaises(lc.ControlError, isolated.switch_model, '/m/beta.gguf')
        lease.assert_not_called(); stop.assert_not_called()


class IdentityLocale(unittest.TestCase):
    """Ownership must not depend on the locale of whatever runs the check."""

    def test_process_identity_always_reads_ps_in_the_c_locale(self):
        calls = []

        def run(command, **kwargs):
            calls.append(kwargs.get('env') or {})
            field = command[-1].rstrip('=')
            value = {'lstart': 'Thu Nov 26 07:37:14 2026', 'comm': '/venv/bin/python',
                     'command': '/venv/bin/python app/server.py --port 8093', 'stat': 'S'}[field]
            return type('Result', (), {'returncode': 0, 'stdout': value + '\n'})()
        with patch.dict(os.environ, {'LANG': 'en_GB.UTF-8', 'LC_ALL': 'en_GB.UTF-8'}), \
                patch.object(lc.subprocess, 'run', side_effect=run):
            identity = lc.process_identity(65352)
        self.assertEqual(len(calls), 4)
        for env in calls:
            self.assertEqual(env.get('LC_ALL'), 'C')
            self.assertEqual(env.get('LANG'), 'C')
        self.assertEqual(identity['lstart'], 'Thu Nov 26 07:37:14 2026')

    def test_a_record_written_in_one_locale_verifies_from_another(self):
        record = {'root': str(Path('/synthetic/root').resolve()),
                  'identity': {'pid': 65352, 'lstart': 'Thu Nov 26 07:37:14 2026', 'comm': '/venv/bin/python',
                               'command': '/venv/bin/python app/server.py --port 8093'}}
        formats = {'C': 'Thu Nov 26 07:37:14 2026', 'en_GB.UTF-8': 'Thu 26 Nov 07:37:14 2026'}

        def run(command, **kwargs):
            locale = (kwargs.get('env') or os.environ).get('LC_ALL', 'en_GB.UTF-8')
            field = command[-1].rstrip('=')
            value = {'lstart': formats[locale], 'comm': '/venv/bin/python',
                     'command': '/venv/bin/python app/server.py --port 8093', 'stat': 'S'}[field]
            return type('Result', (), {'returncode': 0, 'stdout': value + '\n'})()
        with patch.dict(os.environ, {'LC_ALL': 'en_GB.UTF-8'}), patch.object(lc.subprocess, 'run', side_effect=run):
            self.assertTrue(lc.owns(record, '/synthetic/root'))


class Switching(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        models = self.root / 'models'; models.mkdir()
        self.alpha = models / 'alpha-synthetic.gguf'; self.beta = models / 'beta-synthetic.gguf'
        for path in (self.alpha, self.beta):
            path.write_bytes(b'GGUF synthetic')
        self.binary = self.root / 'synthetic-llama-server'; self.binary.write_text('#!/bin/sh\nexit 1\n'); self.binary.chmod(0o755)
        self.controller = lc.Controller(self.root, {'REVIEWER_STORE': str(self.root), 'LLAMA_SERVER_BIN': str(self.binary),
                                                    'QWEN_STARTUP_TIMEOUT': '2'})
        self.record = {'root': str(self.root), 'identity': {'pid': 1, 'command': 'llama-server --port 8081'}}
        self.catalogue = {'models': [{'model': str(self.alpha)}, {'model': str(self.beta)}], 'excluded': [], 'searched': []}
        self.served = {'path': str(self.alpha)}
        self.stack = [patch.object(self.controller, 'management_facts', return_value=facts(checkout=str(self.root))),
                      patch.object(self.controller, 'models', return_value=self.catalogue),
                      patch.object(self.controller, 'peers_idle'),
                      patch.object(self.controller, 'record', return_value=self.record),
                      patch.object(self.controller, '_serves', return_value=True),
                      patch.object(lc, 'Lease'),
                      patch.object(lc, 'port_open', return_value=False),
                      patch.object(lc.time, 'sleep')]
        for item in self.stack:
            item.start(); self.addCleanup(item.stop)

    def get_json(self, url):
        if self.served['path'] is None:
            return None
        return {'model_path': self.served['path']} if url.endswith('/props') else {'status': 'ok'}

    def test_owned_server_is_switched_and_success_requires_the_reported_identity(self):
        def spawn(kind, command, env):
            self.assertIn(str(self.beta), command)
            self.served['path'] = str(self.beta)
            return self.record
        with patch.object(lc, 'get_json', side_effect=self.get_json), \
                patch.object(lc, 'terminate_owned', side_effect=lambda record, root: self.served.update(path=None)) as stop, \
                patch.object(self.controller, 'spawn', side_effect=spawn) as started, \
                patch.object(lc, 'owns', return_value=True):
            result = self.controller.switch_model(str(self.beta))
        self.assertEqual(result, {'model': str(self.beta), 'changed': True})
        stop.assert_called_once_with(self.record, self.controller.root)
        self.assertEqual(started.call_count, 1)
        self.assertNotIn('--lazy-mode', started.call_args[0][1])

    def test_same_model_is_not_restarted(self):
        with patch.object(lc, 'get_json', side_effect=self.get_json), patch.object(lc, 'terminate_owned') as stop, \
                patch.object(self.controller, 'spawn') as started:
            self.assertEqual(self.controller.switch_model(str(self.alpha))['changed'], False)
        stop.assert_not_called(); started.assert_not_called()

    def test_failed_load_reports_observed_state_without_claiming_the_previous_model(self):
        def spawn(kind, command, env):
            return self.record                       # starts, then exits: ownership lapses
        with patch.object(lc, 'get_json', side_effect=self.get_json), \
                patch.object(lc, 'terminate_owned', side_effect=lambda record, root: self.served.update(path=None)), \
                patch.object(self.controller, 'spawn', side_effect=spawn), patch.object(lc, 'owns', return_value=False):
            with self.assertRaises(lc.ControlError) as caught:
                self.controller.switch_model(str(self.beta))
        message = str(caught.exception)
        self.assertIn('Model could not load', message)
        self.assertIn('previous model was stopped before loading began', message)
        self.assertIn('No model server is answering now', message)
        self.assertNotIn('remains available', message)

    def test_mismatched_reported_identity_is_a_failure(self):
        def spawn(kind, command, env):
            self.served['path'] = '/m/some-other-model.gguf'
            return self.record
        with patch.object(lc, 'get_json', side_effect=self.get_json), \
                patch.object(lc, 'terminate_owned', side_effect=lambda record, root: self.served.update(path=None)), \
                patch.object(self.controller, 'spawn', side_effect=spawn), patch.object(lc, 'owns', return_value=True):
            with self.assertRaisesRegex(lc.ControlError, 'does not match the selection') as caught:
                self.controller.switch_model(str(self.beta))
        self.assertIn('reports some-other-model.gguf', str(caught.exception))

    def test_permission_is_rechecked_under_the_lease(self):
        with patch.object(self.controller, 'management_facts',
                          return_value=facts(checkout=str(self.root), connected=connected(dev=True))), \
                patch.object(lc, 'terminate_owned') as stop:
            with self.assertRaisesRegex(lc.ControlError, 'development reviewer application is running'):
                self.controller.switch_model(str(self.beta))
        stop.assert_not_called()

    def test_ownership_lost_between_decision_and_stop_leaves_the_process_alone(self):
        with patch.object(lc, 'get_json', side_effect=self.get_json), patch.object(self.controller, '_serves', return_value=False), \
                patch.object(lc, 'terminate_owned') as stop:
            with self.assertRaisesRegex(lc.ControlError, 'could not be confirmed again'):
                self.controller.switch_model(str(self.beta))
        stop.assert_not_called()


class Identity(unittest.TestCase):
    def run_switch(self, reported, require_identity):
        switch = ms.ModelSwitch()
        switch.begin('/m/beta.gguf')
        ms.perform_switch(switch, '/m/beta.gguf', command=['x'], cwd='.', reload=lambda target: reported,
                          timeout=1, run=lambda *a, **k: Completed(0, 'ok'), require_identity=require_identity)
        return switch.snapshot()

    def test_controller_switch_requires_a_reported_matching_identity(self):
        self.assertEqual(self.run_switch('beta.gguf', True)['state'], 'loaded')
        missing = self.run_switch('', True)
        self.assertEqual(missing['state'], 'failed')
        self.assertIn('did not report which model', missing['error'])
        self.assertEqual(self.run_switch('alpha.gguf', True)['state'], 'failed')

    def test_failed_controller_command_is_reported_with_its_message(self):
        switch = ms.ModelSwitch(); switch.begin('/m/beta.gguf')
        message = 'Model could not load. The previous model was stopped before loading began. No model server is answering now.'
        ms.perform_switch(switch, '/m/beta.gguf', command=['x'], cwd='.', reload=lambda t: 'beta.gguf', timeout=1,
                          run=lambda *a, **k: Completed(1, '', message), require_identity=True)
        state = switch.snapshot()
        self.assertEqual(state['state'], 'failed')
        self.assertIn('No model server is answering now', state['error'])


class BrowserController(Base):
    """The browser's Switch Model Server path for a controller-owned server, end to end with mocks."""

    def setUp(self):
        super().setUp()
        self.mode('external')
        self.facts['owner'] = 'controller'

    def test_external_mode_application_switches_a_controller_owned_server_in_place(self):
        gate, commands = threading.Event(), []

        def run(command, **kwargs):
            commands.append(command)
            gate.wait(5)
            return Completed(0, json.dumps({'model': str(self.beta), 'changed': True}))
        handle = backend.LlamaServerModel(str(self.beta), base_url=URL)
        self.load.side_effect = None
        self.load.return_value = (handle, backend.GGUFTokenizer(str(self.beta)))
        self.serve({'/health': {'status': 'ok'}, '/props': {'model_path': str(self.beta)}})
        with patch.object(subprocess, 'run', side_effect=run), \
                patch.object(backend, 'served_model_name', return_value='beta-synthetic.gguf'), \
                TestClient(server.app) as client:
            before = client.get('/api/server/status').json()
            self.assertTrue(before['restart_available'], before)
            started = client.post('/api/server/restart', json={'model': str(self.beta)})
            self.assertEqual(started.status_code, 200, started.text)
            self.assertEqual(started.json()['method'], 'in-place')
            blocked = client.post('/api/review', files={'file': ('bench.txt', b'synthetic')})
            self.assertEqual(blocked.status_code, 409)
            gate.set()
            self.wait_for_switch()
            after = client.get('/api/server/status').json()
            configuration = client.get('/api/review/configuration').json()
        command = commands[0]
        self.assertTrue(command[1].endswith('scripts/reviewer_control.sh'))
        self.assertEqual(command[2:4], ['switch-model', '--model'])
        self.assertIn('--requester', command); self.assertIn('normal', command)
        self.assertEqual(command[-2:], ['--caller-pid', str(os.getpid())])
        self.assertEqual(after['switch']['state'], 'loaded')
        self.assertEqual(after['loaded_model'], 'beta-synthetic.gguf')
        # Reconnection: the application now uses a new handle for the new model,
        # and the effective configuration is resolved for it.
        self.assertEqual(server.MODEL_NAME, str(self.beta))
        self.assertEqual(rp.MODEL_NAME, str(self.beta))
        self.assertIs(server.model, handle)
        self.assertIn('beta-synthetic', json.dumps(configuration))
        self.assertNotIn('alpha-synthetic', json.dumps(configuration))

    def test_another_connected_application_hides_the_switch_and_refuses_it(self):
        self.facts['connected'] = {'normal': True, 'dev': True}
        self.serve({'/health': {'status': 'ok'}, '/props': {'model_path': str(self.alpha)}})
        with patch.object(subprocess, 'run') as run, TestClient(server.app) as client:
            status = client.get('/api/server/status').json()
            refused = client.post('/api/server/restart', json={'model': str(self.beta)})
        self.assertFalse(status['restart_available'])
        self.assertIn('development reviewer application is also connected', status['restart_unavailable_reason'])
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(refused.json()['error'], status['restart_unavailable_reason'])
        run.assert_not_called()

    def test_running_review_refuses_the_switch(self):
        self.serve({'/health': {'status': 'ok'}, '/props': {'model_path': str(self.alpha)}})
        with patch.object(server, 'review_jobs', {'x': {'status': 'running'}}), \
                patch.object(subprocess, 'run') as run, TestClient(server.app) as client:
            status = client.get('/api/server/status').json()
            refused = client.post('/api/server/restart', json={'model': str(self.beta)})
        self.assertFalse(status['restart_available'])
        self.assertEqual(status['restart_unavailable_reason'], lc.MSG_BUSY)
        self.assertEqual(refused.status_code, 409)
        run.assert_not_called()

    def test_isolated_application_is_refused(self):
        self.serve({'/health': {'status': 'ok'}, '/props': {'model_path': str(self.alpha)}})
        with patch.object(server, '_launcher_instance', return_value='isolated'), \
                patch.object(subprocess, 'run') as run, TestClient(server.app) as client:
            status = client.get('/api/server/status').json()
            refused = client.post('/api/server/restart', json={'model': str(self.beta)})
        self.assertEqual(status['restart_unavailable_reason'], lc.MSG_ISOLATED)
        self.assertEqual(refused.status_code, 409)
        run.assert_not_called()

    def test_external_server_keeps_the_manual_command_and_is_never_switched(self):
        self.facts['owner'] = None
        self.serve({'/health': {'status': 'ok'}, '/props': {'model_path': str(self.alpha)}})
        with patch.object(subprocess, 'run') as run, TestClient(server.app) as client:
            refused = client.post('/api/server/restart', json={'model': str(self.beta)})
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(refused.json()['error'], lc.MSG_EXTERNAL)
        self.assertIn('manual_command', refused.json())
        run.assert_not_called()

    def test_instance_names_come_from_the_launcher_or_known_ports(self):
        cases = [({'AMR_LAUNCHER_INSTANCE': 'dev'}, 8091, 'dev'),
                 ({'QWEN_REVIEW_STORE': '/x/local_results/launcher-isolated/sessions'}, 8091, 'isolated'),
                 ({}, 8093, 'isolated'), ({}, 8092, 'dev'), ({}, 8091, 'normal'), ({}, 8095, 'unknown')]
        for env, port, expected in cases:
            clean = {k: v for k, v in os.environ.items() if k not in ('AMR_LAUNCHER_INSTANCE', 'QWEN_REVIEW_STORE', 'REVIEWER_PORT', 'REVIEWER_DEV_PORT')}
            clean.update(env)
            with patch.dict(os.environ, clean, clear=True), patch.object(server, 'SERVER_PORT', port):
                self.assertEqual(self._real_instance(), expected, (env, port))

    def _real_instance(self):
        # Base patches _launcher_instance; call the original implementation.
        return type(self)._original_instance()


BrowserController._original_instance = staticmethod(server._launcher_instance)


class BrowserInterface(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / 'app/chat.html').read_text()

    def test_controls_are_distinct_and_the_reason_is_shown(self):
        self.assertIn('>Refresh Models</button>', self.html)
        self.assertIn('>Switch Model Server</button>', self.html)
        self.assertIn('id="modelManagementNote"', self.html)
        self.assertIn("'Model switching is unavailable: ' + reason", self.html)
        # Existing names kept.
        self.assertIn('id="restartBtn" onclick="restartWithSelectedModel()"', self.html)
        self.assertIn('function applyRestartAvailability(s)', self.html)

    def test_selector_is_a_real_switch_only_when_the_controller_allows_it(self):
        self.assertIn("if (d.mode === 'external' && !d.restart_available) {", self.html)
        self.assertIn("if (s.mode === 'external' && !allowed) {", self.html)


class LauncherThroughReviewer(unittest.TestCase):
    """The launcher's Switch Model uses the running reviewer's in-place switch and waits for confirmation."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.controller = lc.Controller(self.root, {'REVIEWER_STORE': str(self.root), 'QWEN_STARTUP_TIMEOUT': '1'})
        self.detail = {'checkout': str(self.root), 'shared_model_coordination': True}

    def reply(self, payload):
        class Reply:
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def read(s): return json.dumps(payload).encode()
        return Reply()

    def run_switch(self, statuses, props, method='in-place'):
        posted = []

        def urlopen(request, timeout=None):
            posted.append((request.full_url, json.loads(request.data)))
            return self.reply({'status': 'switching', 'method': method})

        def get_json(url):
            if url.endswith('/api/launcher/status'):
                return self.detail
            if url.endswith('/api/server/status'):
                return statuses.pop(0) if len(statuses) > 1 else statuses[0]
            if url.endswith('/props'):
                return props
            return {'status': 'ok'}
        with patch.object(lc.urllib.request, 'urlopen', side_effect=urlopen), \
                patch.object(lc, 'get_json', side_effect=get_json), patch.object(lc.time, 'sleep'):
            return posted, self.controller.switch_model_via_reviewer('/m/beta.gguf')

    def test_success_only_after_the_reviewer_and_the_server_confirm_the_new_model(self):
        statuses = [{'switch': {'state': 'loading'}}, {'switch': {'state': 'loaded'}}]
        posted, result = self.run_switch(statuses, {'model_path': '/m/beta.gguf'})
        self.assertEqual(posted, [('http://127.0.0.1:8091/api/server/restart', {'model': '/m/beta.gguf'})])
        self.assertEqual(result, {'model': '/m/beta.gguf', 'changed': True, 'via': 'reviewer'})

    def test_a_reported_load_with_another_model_on_the_server_is_not_success(self):
        with self.assertRaisesRegex(lc.ControlError, 'does not report the selected model'):
            self.run_switch([{'switch': {'state': 'loaded'}}], {'model_path': '/m/alpha.gguf'})

    def test_a_failed_switch_is_reported(self):
        with self.assertRaisesRegex(lc.ControlError, 'The switch failed: synthetic load failure'):
            self.run_switch([{'switch': {'state': 'failed', 'error': 'synthetic load failure'}}], {})

    def test_a_reviewer_restart_instead_of_a_switch_is_not_reported_as_switched(self):
        with self.assertRaisesRegex(lc.ControlError, 'did not start an in-place model switch'):
            self.run_switch([{'switch': {'state': 'loaded'}}], {'model_path': '/m/beta.gguf'}, method='full-restart')

    def test_a_refusal_carries_the_reviewers_reason(self):
        def refuse(request, timeout=None):
            raise lc.urllib.error.HTTPError(request.full_url, 409, 'Conflict', {}, io.BytesIO(json.dumps({'error': lc.MSG_BUSY}).encode()))
        with patch.object(lc.urllib.request, 'urlopen', side_effect=refuse), \
                patch.object(lc, 'get_json', return_value=self.detail):
            with self.assertRaisesRegex(lc.ControlError, 'model work is running'):
                self.controller.switch_model_via_reviewer('/m/beta.gguf')

    def test_isolated_and_foreign_reviewers_are_refused(self):
        self.assertRaises(lc.ControlError, lc.Controller(self.root, {}, isolated=True).switch_model_via_reviewer, '/m/b.gguf')
        with patch.object(lc, 'get_json', return_value={'checkout': '/elsewhere'}):
            with self.assertRaisesRegex(lc.ControlError, 'could not confirm'):
                self.controller.switch_model_via_reviewer('/m/beta.gguf')

    def test_command_line_routes_the_launcher_through_a_running_reviewer_without_holding_the_lock(self):
        out = io.StringIO()
        with patch.object(sys, 'argv', ['x', 'switch-model', '--model', '/m/beta.gguf']), \
                patch.object(lc, 'Controller', return_value=self.controller), patch.object(lc, 'port_open', return_value=True), \
                patch.object(self.controller, 'transaction', side_effect=AssertionError('lock taken')), \
                patch.object(self.controller, 'switch_model_via_reviewer', return_value={'via': 'reviewer'}) as via, \
                patch.object(self.controller, 'switch_model') as direct, redirect_stdout(out):
            self.assertEqual(lc.main(), 0)
        via.assert_called_once(); direct.assert_not_called()

    def test_the_reviewers_own_request_is_never_routed_back_to_itself(self):
        with patch.object(sys, 'argv', ['x', 'switch-model', '--model', '/m/beta.gguf', '--requester', 'normal']), \
                patch.object(lc, 'Controller', return_value=self.controller), patch.object(lc, 'port_open', return_value=True), \
                patch.object(self.controller, 'switch_model_via_reviewer') as via, \
                patch.object(self.controller, 'switch_model', return_value={}) as direct, redirect_stdout(io.StringIO()):
            self.assertEqual(lc.main(), 0)
        via.assert_not_called(); direct.assert_called_once()


class StopControls(unittest.TestCase):
    """Stop Reviewer, Stop AI Model and Stop All: graceful only, owned processes only."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.c = lc.Controller(self.root, {'REVIEWER_STORE': str(self.root)})
        self.record = {'root': str(self.root), 'identity': {'pid': 4242, 'command': 'llama-server --port 8081'}}
        self.facts = facts(checkout=str(self.root), connected=connected())

    def test_graceful_stop_is_never_forced(self):
        with patch.object(lc, 'owns', return_value=True), patch.object(lc.os, 'kill') as kill, \
                patch.object(lc.time, 'monotonic', side_effect=[0, 0, 99, 99]), patch.object(lc.time, 'sleep'):
            with self.assertRaisesRegex(lc.ControlError, 'still running and was not forced'):
                lc.terminate_owned(self.record, self.root, timeout=1, escalate=False, label='model server')
        kill.assert_called_once_with(4242, lc.signal.SIGTERM)

    def test_stop_ai_model_requires_an_owned_server_and_no_connected_reviewer(self):
        with patch.object(self.c, '_serves', return_value=False), patch.object(lc, 'terminate_owned') as stop:
            self.assertRaisesRegex(lc.ControlError, 'never stopped here', self.c.unload)
        stop.assert_not_called()
        for name in ('normal', 'dev', 'isolated'):
            busy = dict(self.facts, connected=connected(**{name: True}))
            with patch.object(self.c, '_serves', return_value=True), patch.object(self.c, 'management_facts', return_value=busy), \
                    patch.object(lc, 'terminate_owned') as stop:
                self.assertRaisesRegex(lc.ControlError, 'still connected', self.c.unload)
            stop.assert_not_called()
        with patch.object(self.c, '_serves', return_value=True), patch.object(self.c, 'management_facts', return_value=self.facts), \
                patch.object(self.c, 'record', return_value=self.record), patch.object(self.c, 'peers_idle'), patch.object(lc, 'Lease'), \
                patch.object(lc, 'terminate_owned') as stop:
            self.c.unload()
        stop.assert_called_once_with(self.record, self.c.root, timeout=30, escalate=False, label='model server')

    def run_stop_all(self, reviewer_running=True, reviewer_owned=True, model_owned=True, others=None, model_port=True):
        calls = []
        facts_value = dict(self.facts, connected=connected(**(others or {})))
        with patch.object(lc, 'port_open', side_effect=lambda h, p: reviewer_running if p == 8091 else model_port), \
                patch.object(lc, 'owns', return_value=reviewer_owned), \
                patch.object(self.c, '_serves', return_value=model_owned), \
                patch.object(self.c, 'management_facts', return_value=facts_value), \
                patch.object(self.c, 'stop_app', side_effect=lambda dev=False: calls.append('reviewer')), \
                patch.object(self.c, 'unload', side_effect=lambda: calls.append('model')):
            return calls, self.c.stop_all()

    def test_stop_all_stops_the_reviewer_then_the_model(self):
        calls, result = self.run_stop_all()
        self.assertEqual(calls, ['reviewer', 'model'])
        self.assertIn('The reviewer has stopped.', result['message'])
        self.assertIn('released its memory', result['message'])

    def test_stop_all_leaves_a_foreign_reviewer_and_everything_else_alone(self):
        with self.assertRaisesRegex(lc.ControlError, 'not started by this launcher'):
            self.run_stop_all(reviewer_owned=False)

    def test_stop_all_keeps_the_model_while_another_reviewer_is_connected(self):
        calls, result = self.run_stop_all(others={'dev': True})
        self.assertEqual(calls, ['reviewer'])
        self.assertIn('development reviewer application is connected', result['message'])

    def test_stop_all_never_stops_an_external_model_server(self):
        calls, result = self.run_stop_all(model_owned=False)
        self.assertEqual(calls, ['reviewer'])
        self.assertIn('managed outside this launcher', result['message'])

    def test_a_reviewer_that_will_not_stop_leaves_the_model_untouched(self):
        def fail(dev=False):
            raise lc.ControlError('The reviewer application (pid 1) did not stop within 20 seconds of a graceful stop request.')
        with patch.object(lc, 'port_open', return_value=True), patch.object(lc, 'owns', return_value=True), \
                patch.object(self.c, 'stop_app', side_effect=fail), patch.object(self.c, 'unload') as unload:
            self.assertRaisesRegex(lc.ControlError, 'did not stop', self.c.stop_all)
        unload.assert_not_called()

    def test_isolated_mode_has_no_stop_all_or_model_stop(self):
        isolated = lc.Controller(self.root, {}, isolated=True)
        self.assertRaises(lc.ControlError, isolated.stop_all)
        self.assertRaises(lc.ControlError, isolated.unload)

    def test_window_permissions(self):
        app_running = {'running': True, 'owned': True}
        status = {'applications': [dict(app_running), {'running': False}]}
        self.assertTrue(lc._stop_all(self.c, 'owned', app_running)['allowed'])
        self.assertFalse(lc._stop_all(self.c, 'external', {'running': True, 'owned': False})['allowed'])
        self.assertTrue(lc._stop_all(self.c, 'owned', {'running': False, 'owned': False})['allowed'])
        self.assertFalse(lc._model_stop(self.c, 'owned', status)['allowed'])
        self.assertIn('Stop All', lc._model_stop(self.c, 'owned', status)['reason'])
        self.assertTrue(lc._model_stop(self.c, 'owned', {'applications': [{'running': False}]})['allowed'])
        self.assertIn('never stopped here', lc._model_stop(self.c, 'external', {'applications': []})['reason'])


if __name__ == '__main__':
    unittest.main()
