"""Synthetic checks for the native control window's data contract; no service is started or stopped."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
import reviewer_lifecycle as lc  # noqa: E402

SWIFT = ROOT / 'scripts/native_launcher/main.swift'
BUILDER = ROOT / 'scripts/build_native_launcher.sh'
MOCK = ROOT / 'scripts/native_launcher/mock_control.py'


def app_entry(running=False, owned=False, confirmed=False, busy=None, port=8091):
    return dict(instance='normal', address=f'http://127.0.0.1:{port}', running=running, owned=owned,
                confirmed=confirmed, busy=busy)


def status(apps, state='loaded and available', owned=False, model='/m/Qwen3.8-Flash-Next-Q6_K.gguf', vision='unconfirmed'):
    return {'model_url': 'http://127.0.0.1:8081', 'applications': apps,
            'model': dict(state=state, owned=owned, model=model, context=32768, vision=vision)}


class ReadableNames(unittest.TestCase):
    def test_names_come_from_file_names_with_quantisation_secondary(self):
        cases = {
            '/m/Qwen3.8-Flash-Next-Q6_K.gguf': ('Qwen3.8 Flash Next', 'Q6_K'),
            '/m/gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf': ('Gemma 4 26B A4B', 'UD-Q4_K_XL'),
            '/m/Qwen3.6-27B-Q8_0-00001-of-00002.gguf': ('Qwen3.6 27B', 'Q8_0'),
            '/m/model.gguf': ('Model', ''),
            '': ('', ''),
            None: ('', ''),
        }
        for path, expected in cases.items():
            self.assertEqual(lc.readable_model_name(path), expected, path)

    def test_a_file_name_that_is_only_a_quantisation_is_not_emptied(self):
        name, quant = lc.readable_model_name('/m/Q4_K_M.gguf')
        self.assertTrue(name)
        self.assertEqual(quant, 'Q4_K_M')


class Summary(unittest.TestCase):
    def controller(self, isolated=False):
        root = Path(self.temp.name)
        env = {'REVIEWER_STORE': str(root / 'store'), 'REVIEWER_DEV_STORE': str(root / 'dev')}
        return lc.Controller(root, env, isolated=isolated)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def summary(self, c, apps, owner=None, reachable=True, healthy=True, connected=None, **model):
        fact = {'url': c.url, 'local': True, 'reachable': reachable, 'healthy': healthy, 'model_path': model.get('model'),
                'owner': owner, 'connected': connected or {}, 'checkout': str(c.root)}
        state = 'loaded and available' if healthy else ('loading or unavailable' if reachable else 'not running')
        with patch.object(lc.Controller, 'management_facts', return_value=fact):
            return lc.launcher_summary(c, status(apps, state=state, **model))

    def test_isolated_profile_never_offers_model_changes(self):
        c = self.controller(isolated=True)
        result = self.summary(c, [app_entry(port=8093)], owner='controller')
        self.assertEqual(result['profile'], 'isolated')
        self.assertFalse(result['switching']['allowed'])
        self.assertEqual(result['switching']['reason'], lc.MSG_ISOLATED)
        self.assertFalse(result['load_on_start'])
        self.assertEqual(result['application']['address'], 'http://127.0.0.1:8093')
        self.assertTrue(result['application']['store'].endswith('launcher-isolated/sessions'))

    def test_externally_managed_model_is_labelled_and_cannot_be_switched(self):
        result = self.summary(self.controller(), [app_entry(), app_entry(port=8092)])
        self.assertEqual(result['model']['management'], 'external')
        self.assertFalse(result['switching']['allowed'])
        self.assertIn('externally managed', result['switching']['reason'])
        self.assertEqual(result['model']['name'], 'Qwen3.8 Flash Next')
        self.assertEqual(result['model']['quantisation'], 'Q6_K')

    def test_owned_model_with_no_running_application_can_be_switched(self):
        result = self.summary(self.controller(), [app_entry(), app_entry(port=8092)], owner='controller')
        self.assertTrue(result['switching']['allowed'])
        self.assertEqual(result['model']['management'], 'owned')

    def test_a_running_coordinated_reviewer_switches_for_the_launcher(self):
        c = self.controller()
        fact = {'url': c.url, 'local': True, 'reachable': True, 'healthy': True, 'model_path': '/m/a.gguf',
                'owner': 'controller', 'connected': {'normal': True}, 'checkout': str(c.root),
                'requester_detail': {'checkout': str(c.root), 'shared_model_coordination': True, 'model_url': c.url,
                                     'busy': False, 'switching': False, 'pid': 7}}
        with patch.object(lc.Controller, 'management_facts', return_value=fact):
            result = lc.launcher_summary(c, status([app_entry(running=True, owned=True, confirmed=True), app_entry(port=8092)]))
        self.assertTrue(result['switching']['allowed'])
        self.assertEqual(result['switching']['route'], 'reviewer')
        busy = dict(fact, requester_detail=dict(fact['requester_detail'], busy=True))
        with patch.object(lc.Controller, 'management_facts', return_value=busy):
            result = lc.launcher_summary(c, status([app_entry(running=True, owned=True, confirmed=True), app_entry(port=8092)]))
        self.assertFalse(result['switching']['allowed'])
        self.assertEqual(result['switching']['reason'], lc.MSG_BUSY)

    def test_any_running_application_blocks_launcher_switching(self):
        for name, apps in (('normal', [app_entry(running=True, owned=True, confirmed=True), app_entry(port=8092)]),
                           ('dev', [app_entry(), app_entry(running=True, confirmed=True, port=8092)])):
            result = self.summary(self.controller(), apps, owner='controller', connected={name: True})
            self.assertFalse(result['switching']['allowed'])
            if name == 'normal':
                # The launcher asks the running reviewer; without its coordination details it cannot switch.
                self.assertEqual(result['switching']['reason'], lc.MSG_UNCOORDINATED)
            else:
                self.assertIn('Stop it before switching', result['switching']['reason'])

    def test_no_model_and_no_application_loads_on_start_but_does_not_switch(self):
        result = self.summary(self.controller(), [app_entry(), app_entry(port=8092)], reachable=False, healthy=False, model=None)
        self.assertFalse(result['switching']['allowed'])
        self.assertTrue(result['load_on_start'])
        self.assertEqual(result['model']['management'], 'none')
        self.assertFalse(result['model']['loaded'])
        self.assertEqual(result['model']['name'], '')

    def test_loading_model_blocks_switching(self):
        result = self.summary(self.controller(), [app_entry(), app_entry(port=8092)], owner='controller', healthy=False, model=None)
        self.assertFalse(result['switching']['allowed'])
        self.assertEqual(result['switching']['reason'], lc.MSG_LOADING)

    def test_application_states_stop_and_restart_permission(self):
        c = self.controller()
        owned = self.summary(c, [app_entry(running=True, owned=True, confirmed=True), app_entry(port=8092)])
        self.assertEqual(owned['application']['state'], 'running'); self.assertTrue(owned['application']['can_stop'])
        self.assertTrue(owned['restart']['allowed']); self.assertIn('model server is not changed', owned['restart']['note'])
        external = self.summary(c, [app_entry(running=True, confirmed=True), app_entry(port=8092)])['application']
        self.assertEqual(external['state'], 'running'); self.assertFalse(external['can_stop'])
        self.assertIn('left alone', external['stop_note'])
        occupied = self.summary(c, [app_entry(running=True), app_entry(port=8092)])
        self.assertEqual(occupied['application']['state'], 'port occupied'); self.assertFalse(occupied['restart']['allowed'])
        stopped = self.summary(c, [app_entry(), app_entry(port=8092)])['application']
        self.assertEqual(stopped['state'], 'stopped'); self.assertFalse(stopped['can_stop'])

    def test_vision_is_available_only_when_the_server_reports_true(self):
        c = self.controller()
        for raw, expected in ((True, 'available'), (False, 'unavailable'), ('unconfirmed', 'unconfirmed'), (None, 'unconfirmed')):
            result = self.summary(c, [app_entry(), app_entry(port=8092)], vision=raw)
            self.assertEqual(result['model']['vision'], expected)


class Models(unittest.TestCase):
    def test_discovered_models_are_annotated_and_exclusions_are_not_selectable(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for name in ['Qwen3.8-Flash-Next-Q6_K.gguf', 'Qwen3.6-27B-Q8_0-00001-of-00002.gguf',
                         'Qwen3.6-27B-Q8_0-00002-of-00002.gguf', 'nomic-embed-text-v1.5-Q8_0.gguf',
                         'gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf', 'mmproj-gemma-F16.gguf']:
                (folder / name).write_bytes(b'GGUF synthetic')
            result = lc.catalogue.scan_models(str(folder), None)
            lc.launcher_models(result, str(folder / 'Qwen3.8-Flash-Next-Q6_K.gguf'))
        names = {m['display_name']: m for m in result['models']}
        self.assertEqual(set(names), {'Qwen3.8 Flash Next', 'Qwen3.6 27B', 'Gemma 4 26B A4B'})
        self.assertTrue(all(m['selectable'] for m in result['models']))
        self.assertTrue(names['Qwen3.8 Flash Next']['loaded'])
        self.assertFalse(names['Gemma 4 26B A4B']['loaded'])
        self.assertTrue(names['Gemma 4 26B A4B']['projector'])
        self.assertEqual(names['Qwen3.6 27B']['parts'], 2)
        self.assertEqual(names['Qwen3.6 27B']['compatibility'], 'unconfirmed')
        embedding = [e for e in result['excluded'] if 'embedding' in e['reason']]
        self.assertEqual(len(embedding), 1)
        self.assertFalse(embedding[0]['selectable'])


class CommandLine(unittest.TestCase):
    def run_main(self, argv):
        out = io.StringIO()
        with patch.object(sys, 'argv', ['reviewer_lifecycle.py'] + argv), redirect_stdout(out):
            code = lc.main()
        return code, out.getvalue()

    def test_status_and_models_do_not_take_the_operation_lock(self):
        fake = {'model_url': 'http://127.0.0.1:8081', 'applications': [app_entry(), app_entry(port=8092)],
                'model': dict(state='not running', owned=False, model=None, context=None, vision='unconfirmed')}
        with tempfile.TemporaryDirectory() as directory:
            env = {'REVIEWER_STORE': directory, 'REVIEWER_DEV_STORE': directory}
            real = lc.Controller

            def make(*args, **kwargs):
                return real(Path(directory), env, isolated=kwargs.get('isolated', False))
            # No reviewer is running in this scenario. Without this, the outcome
            # depended on whether something on this computer listened on 8091:
            # switch-model is then delegated to that reviewer and, by design,
            # takes no launcher lock (see the delegated-path test below).
            with patch.object(lc, 'Controller', side_effect=make), \
                 patch.object(real, 'transaction', side_effect=AssertionError('lock taken')), \
                 patch.object(real, 'status', return_value=fake), \
                 patch.object(real, 'models', return_value={'models': [], 'excluded': [], 'searched': []}), \
                 patch.object(lc, 'get_json', return_value=None), \
                 patch.object(lc, 'port_open', return_value=False):
                code, output = self.run_main(['status'])
                self.assertEqual(code, 0)
                self.assertIn('launcher', json.loads(output))
                code, output = self.run_main(['models'])
                self.assertEqual(code, 0)
                code, output = self.run_main(['status', '--plain'])
                self.assertEqual(code, 0)
                self.assertNotIn('launcher', output)
                # Actions still take the lock.
                with self.assertRaisesRegex(AssertionError, 'lock taken'):
                    self.run_main(['stop'])
                with self.assertRaisesRegex(AssertionError, 'lock taken'):
                    self.run_main(['switch-model', '--model', '/m/x.gguf'])


    def test_switch_model_with_a_running_reviewer_is_delegated_and_refused_when_unconfirmed(self):
        """With a reviewer on 8091, switch-model goes through that reviewer and takes no
        launcher lock; an unconfirmed reviewer is refused and nothing is switched."""
        from contextlib import redirect_stderr
        with tempfile.TemporaryDirectory() as directory:
            env = {'REVIEWER_STORE': directory, 'REVIEWER_DEV_STORE': directory}
            real = lc.Controller

            def make(*args, **kwargs):
                return real(Path(directory), env, isolated=kwargs.get('isolated', False))
            err = io.StringIO()
            with patch.object(lc, 'Controller', side_effect=make), \
                 patch.object(real, 'transaction', side_effect=AssertionError('lock taken')), \
                 patch.object(lc, 'get_json', return_value=None), \
                 patch.object(lc, 'port_open', side_effect=lambda host, port: int(port) == 8091), \
                 redirect_stderr(err):
                code, _output = self.run_main(['switch-model', '--model', '/m/x.gguf'])
            self.assertEqual(code, 1)
            self.assertIn('could not confirm it belongs to this checkout; nothing was switched', err.getvalue())
            # stop still takes the lock with a reviewer running.
            with patch.object(lc, 'Controller', side_effect=make), \
                 patch.object(real, 'transaction', side_effect=AssertionError('lock taken')), \
                 patch.object(lc, 'port_open', side_effect=lambda host, port: int(port) == 8091):
                with self.assertRaisesRegex(AssertionError, 'lock taken'):
                    self.run_main(['stop'])


class NativeSource(unittest.TestCase):
    def setUp(self):
        self.swift = SWIFT.read_text()
        self.builder = BUILDER.read_text()

    def test_window_delegates_all_process_control_to_the_lifecycle_controller(self):
        for forbidden in ('kill(', 'pkill', 'killall', 'SIGTERM', 'SIGKILL', 'curl', 'URLSession', 'NSWorkspace.shared.open',
                          'llama-server', 'huggingface', '.terminate()', 'interrupt()', 'lsof'):
            self.assertNotIn(forbidden, self.swift, forbidden)
        self.assertIn('"/bin/bash"', self.swift)
        self.assertIn('scripts/reviewer_control.sh', self.swift)
        self.assertIn('args.append("--isolated")', self.swift)
        commands = set()
        import re
        for match in re.finditer(r'(?:run\(|, |= )\[\s*"([a-z][a-z-]*)"', self.swift):
            commands.add(match.group(1))
        self.assertTrue({'status', 'models', 'start', 'open', 'stop'} <= commands)
        self.assertTrue({'switch-model', 'restart'} <= commands, commands)
        self.assertTrue({'stop-all', 'unload'} <= commands, commands)
        self.assertTrue(commands <= {'status', 'models', 'start', 'open', 'stop', 'unload', 'add-directory', 'switch-model', 'restart', 'stop-all'}, commands)

    def test_window_has_the_required_buttons_and_profile_labels(self):
        for text in ('Start Reviewer', 'Open Reviewer', 'Stop Reviewer', 'Restart Reviewer', 'Switch Model"', '"Stop All"', '"Stop AI Model"', 'Refresh Status', 'Refresh Models', 'Details…',
                     'Test Instance', 'does not unload the AI model', 'externally managed', 'mock control script'):
            self.assertIn(text, self.swift, text)
        # Return may open a running reviewer but never starts one.
        self.assertIn('openButton.keyEquivalent = running ? "\\r" : ""', self.swift)
        self.assertIn('startButton.keyEquivalent = ""', self.swift)
        self.assertNotIn('startButton.keyEquivalent = "\\r"', self.swift)
        self.assertNotIn('switchButton.keyEquivalent = "\\r"', self.swift)

    def test_isolated_profile_hides_model_management_in_details(self):
        self.assertIn('if !config.isolated { alert.addButton(withTitle: "Add Model Folder…") }', self.swift)
        self.assertIn('let canUnload = !config.isolated && flag(server["owned"])', self.swift)

    def test_builder_only_creates_candidates(self):
        self.assertIn('local_results/launcher-candidate/native', self.builder)
        self.assertIn('local.academicmanuscriptreviewer.launcher.isolated', self.builder)
        for forbidden in ('/Applications', 'lsregister', 'open "', 'reviewer_control.sh'):
            self.assertNotIn(forbidden, self.builder, forbidden)
        self.assertIn('<key>ReviewerIsolated</key><$ISOLATED/>', self.builder)

    def test_existing_applescript_fallback_is_kept(self):
        self.assertTrue((ROOT / 'scripts/reviewer_control.applescript').exists())
        self.assertTrue((ROOT / 'scripts/build_reviewer_control.sh').exists())


class NativeSwitchGating(unittest.TestCase):
    def test_switch_and_start_are_separate_and_gated_by_the_shared_decision(self):
        swift = SWIFT.read_text()
        self.assertIn('switchButton.isEnabled = known && switchAllowed && !busy && selectedModelPath != nil && selectionDiffersFromLoaded', swift)
        self.assertIn('if !config.isolated && !modelLoaded && flag(launcher["load_on_start"]), let selected = selectedModelPath {', swift)
        self.assertIn('restartButton.isEnabled = known && running && flag(dict(launcher["restart"])["allowed"]) && !busy', swift)
        self.assertIn('"Model switching is unavailable: " + text(switching["reason"])', swift)
        self.assertNotIn('Load Model and Start', swift)


class Mock(unittest.TestCase):
    def mock(self, scenario, *argv):
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, MOCK_SCENARIO=scenario, MOCK_STATE=str(Path(directory) / 'state.json'), MOCK_DELAY='0')
            results = []
            for args in argv:
                p = subprocess.run([sys.executable, '-B', str(MOCK)] + list(args), capture_output=True, text=True, env=env)
                results.append(p)
            return results

    def test_mock_produces_the_fields_the_window_reads(self):
        status_result, models_result = self.mock('stopped-external', ['status'], ['models'])
        data = json.loads(status_result.stdout)
        for key in ('profile', 'application', 'model', 'switching'):
            self.assertIn(key, data['launcher'])
        models = json.loads(models_result.stdout)
        self.assertTrue(all('display_name' in m and 'selectable' in m for m in models['models']))

    def test_mock_refuses_what_the_real_controller_refuses(self):
        (start,) = self.mock('stopped-external', ['start', '--model', '/synthetic/models/gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf'])
        self.assertEqual(start.returncode, 1)
        self.assertIn('externally managed', start.stderr)
        (stop,) = self.mock('running-external-app', ['stop'])
        self.assertEqual(stop.returncode, 1)
        self.assertIn('left alone', stop.stderr)
        (isolated,) = self.mock('isolated-not-ready', ['start', '--isolated'])
        self.assertEqual(isolated.returncode, 1)
        (external_switch,) = self.mock('stopped-external', ['switch-model', '--model', '/synthetic/models/gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf'])
        self.assertEqual(external_switch.returncode, 1)
        self.assertIn('externally managed', external_switch.stderr)
        (isolated_switch,) = self.mock('stopped-owned', ['switch-model', '--isolated', '--model', '/synthetic/models/x.gguf'])
        self.assertEqual(isolated_switch.returncode, 1)
        self.assertIn('isolated test instance', isolated_switch.stderr)

    def test_mock_switch_of_an_owned_model_and_failure(self):
        target = '/synthetic/models/gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf'
        before, switch, after = self.mock('stopped-owned', ['status'], ['switch-model', '--model', target], ['status'])
        self.assertTrue(json.loads(before.stdout)['launcher']['switching']['allowed'])
        self.assertEqual(switch.returncode, 0, switch.stderr)
        self.assertEqual(json.loads(after.stdout)['model']['model'], target)
        running = self.mock('running-owned-model', ['status'])[0]
        switching = json.loads(running.stdout)['launcher']['switching']
        self.assertTrue(switching['allowed'])          # through the running reviewer
        self.assertEqual(switching['route'], 'reviewer')
        with patch.dict(os.environ, {'MOCK_FAIL_LOAD': '1'}):
            failed, final = self.mock('stopped-owned', ['switch-model', '--model', target], ['status'])
        self.assertEqual(failed.returncode, 1)
        self.assertIn('No model server is answering now', failed.stderr)
        self.assertEqual(json.loads(final.stdout)['launcher']['model']['management'], 'none')

    def test_mock_start_then_stop(self):
        start, after, stop, final = self.mock('stopped-external', ['start'], ['status'], ['stop'], ['status'])
        self.assertEqual(start.returncode, 0)
        self.assertEqual(json.loads(after.stdout)['launcher']['application']['state'], 'running')
        self.assertEqual(stop.returncode, 0)
        self.assertEqual(json.loads(final.stdout)['launcher']['application']['state'], 'stopped')


if __name__ == '__main__':
    unittest.main()
