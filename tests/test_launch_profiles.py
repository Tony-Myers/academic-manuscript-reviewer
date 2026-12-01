"""
Explicit launch profiles: the launcher reproduces a recorded llama-server
command exactly, never picks an executable from PATH, and does not apply one
model's configuration to another. Temporary files and mocked processes only.
"""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
import reviewer_lifecycle as lc  # noqa: E402


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / 'run').mkdir()
        models = self.root / 'models'; models.mkdir()
        self.binary = self.root / 'llama.cpp-flash-next' / 'llama-server'
        self.binary.parent.mkdir(); self.binary.write_text('#!/bin/sh\nexit 1\n'); self.binary.chmod(0o755)
        self.other_binary = self.root / 'homebrew-llama-server'
        self.other_binary.write_text('#!/bin/sh\nexit 1\n'); self.other_binary.chmod(0o755)
        self.flash = models / 'Qwen3.8-Flash-Next-AD-3.84bpw-IQ4_XS-M64-00001-of-00003.gguf'
        self.projector = models / 'mmproj-Qwen3.8-Flash-Next-F16.gguf'
        self.gemma = models / 'gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf'
        for path in (self.flash, self.projector, self.gemma):
            path.write_bytes(b'GGUF synthetic')
        # The exact form of the running Flash-Next command recorded on 26 November.
        self.live = (f'{self.binary} --model {self.flash} --mmproj {self.projector} --host 127.0.0.1 --port 8081 '
                     '--ctx-size 32768 --n-gpu-layers 99 --jinja --flash-attn auto')

    def controller(self, **env):
        base = {'REVIEWER_STORE': str(self.root)}
        base.update(env)
        return lc.Controller(self.root, base)


class Capture(Fixture):
    def captured(self, controller, command=None, pids='32297\n'):
        identity = {'pid': 32297, 'lstart': 'Wed 25 Nov 06:28:14 2026', 'comm': 'llama-server',
                    'command': command or self.live}
        result = type('Result', (), {'stdout': pids, 'returncode': 0})()
        with patch.object(lc.subprocess, 'run', return_value=result) as run, \
                patch.object(lc, 'process_identity', return_value=identity), \
                patch.object(lc, 'terminate_owned') as stop, patch.object(controller, 'spawn') as spawn, \
                patch.object(lc.os, 'kill') as kill:
            outcome = controller.capture_profile()
        stop.assert_not_called(); spawn.assert_not_called(); kill.assert_not_called()
        self.assertEqual(run.call_args.args[0][0], 'lsof')
        return outcome

    def test_running_flash_next_command_is_reproduced_exactly(self):
        outcome = self.captured(self.controller())
        profile = outcome['profile']
        self.assertEqual(outcome['problems'], [])
        self.assertTrue(outcome['reproduces_exactly'])
        self.assertEqual(' '.join(outcome['rebuilt_command']), self.live)
        self.assertEqual(profile['binary'], str(self.binary))
        self.assertEqual(profile['model'], str(self.flash))
        self.assertEqual(profile['projector'], str(self.projector))
        self.assertEqual(profile['ctx_size'], 32768)
        self.assertEqual(profile['n_gpu_layers'], 99)
        self.assertEqual(profile['extra_args'], ['--jinja', '--flash-attn', 'auto'])

    def test_capture_does_not_create_ownership(self):
        controller = self.controller()
        self.captured(controller)
        self.assertFalse((self.root / 'run' / 'control-model.json').exists())
        self.assertIsNone(controller.server_owner())

    def test_capture_refuses_ambiguous_or_foreign_listeners(self):
        with self.assertRaisesRegex(lc.ControlError, 'Expected one process'):
            self.captured(self.controller(), pids='1\n2\n')
        with self.assertRaisesRegex(lc.ControlError, 'not a llama-server'):
            self.captured(self.controller(), command='/usr/bin/python3 -m http.server 8081')

    def test_capture_reports_a_command_for_another_address(self):
        outcome = self.captured(self.controller(), command=self.live.replace('--port 8081', '--port 8099'))
        self.assertIn('the running command does not serve this controller address', outcome['problems'])
        self.assertFalse(outcome['reproduces_exactly'])


class Profiles(Fixture):
    def save_flash(self, controller):
        profile, _, _, _ = lc.parse_server_command(self.live)
        return controller.save_profile(profile)

    def test_saved_profile_is_used_for_exactly_that_model(self):
        controller = self.controller(LLAMA_SERVER_BIN=str(self.other_binary))
        self.save_flash(controller)
        command, source = controller.launch_command({'model': str(self.flash)})
        self.assertEqual(source, 'profile')
        self.assertEqual(' '.join(command), self.live)

    def test_other_models_do_not_inherit_the_flash_next_profile(self):
        controller = self.controller(LLAMA_SERVER_BIN=str(self.other_binary))
        self.save_flash(controller)
        command, source = controller.launch_command({'model': str(self.gemma), 'projector': None})
        self.assertEqual(source, 'generic')
        self.assertEqual(command[0], str(self.other_binary))
        self.assertNotIn('--flash-attn', command)
        self.assertNotIn('--lazy-mode', command)
        self.assertNotIn(str(self.projector), command)

    def test_no_executable_is_taken_from_path(self):
        controller = self.controller(PATH='/opt/homebrew/bin:/usr/bin')
        with self.assertRaisesRegex(lc.ControlError, 'does not choose one from PATH'):
            controller.launch_command({'model': str(self.gemma), 'projector': None})
        for value in ('llama-server', str(self.root / 'missing'), str(self.flash)):
            with self.assertRaises(lc.ControlError):
                self.controller(LLAMA_SERVER_BIN=value).launch_command({'model': str(self.gemma), 'projector': None})

    def test_invalid_profiles_are_refused_and_not_saved(self):
        controller = self.controller()
        profile, _, _, _ = lc.parse_server_command(self.live)
        for change, message in ((dict(projector=str(self.root / 'gone.gguf')), 'projector file not found'),
                                (dict(extra_args=['--jinja', '--port', '9000']), 'may not set'),
                                (dict(binary='llama-server'), 'executable'),
                                (dict(ctx_size='32768'), 'ctx_size')):
            with self.assertRaisesRegex(lc.ControlError, message):
                controller.save_profile(dict(profile, **change))
        self.assertFalse(controller.profiles_path().exists())

    def test_a_saved_profile_that_has_become_invalid_refuses_to_launch(self):
        controller = self.controller()
        self.save_flash(controller)
        self.projector.unlink()
        with self.assertRaisesRegex(lc.ControlError, 'cannot be used: projector file not found'):
            controller.launch_command({'model': str(self.flash)})

    def test_isolated_mode_cannot_save_profiles(self):
        isolated = lc.Controller(self.root, {}, isolated=True)
        profile, _, _, _ = lc.parse_server_command(self.live)
        self.assertRaises(lc.ControlError, isolated.save_profile, profile)


class RefuseBeforeStopping(Fixture):
    def test_switch_without_a_usable_executable_stops_nothing(self):
        controller = self.controller()
        catalogue = {'models': [{'model': str(self.flash)}, {'model': str(self.gemma), 'projector': None}],
                     'excluded': [], 'searched': []}
        facts = {'url': controller.url, 'local': True, 'reachable': True, 'healthy': True, 'model_path': str(self.flash),
                 'owner': 'controller', 'connected': {}, 'checkout': str(controller.root)}
        with patch.object(controller, 'management_facts', return_value=facts), \
                patch.object(controller, 'models', return_value=catalogue), patch.object(controller, 'peers_idle'), \
                patch.object(lc, 'Lease'), patch.object(lc, 'get_json', return_value={'model_path': str(self.flash)}), \
                patch.object(lc, 'terminate_owned') as stop, patch.object(controller, 'spawn') as spawn:
            with self.assertRaisesRegex(lc.ControlError, 'does not choose one from PATH'):
                controller.switch_model(str(self.gemma))
        stop.assert_not_called(); spawn.assert_not_called()

    def test_start_without_a_usable_executable_takes_no_lease(self):
        controller = self.controller()
        with patch.object(controller, 'models', return_value={'models': [{'model': str(self.gemma), 'projector': None}]}), \
                patch.object(lc, 'get_json', return_value=None), patch.object(lc, 'Lease') as lease, \
                patch.object(controller, 'spawn') as spawn:
            self.assertRaises(lc.ControlError, controller.start_model, str(self.gemma))
        lease.assert_not_called(); spawn.assert_not_called()


class CommandLine(Fixture):
    def run_main(self, argv, controller):
        out = io.StringIO()
        with patch.object(sys, 'argv', ['reviewer_lifecycle.py'] + argv), patch.object(lc, 'Controller', return_value=controller), \
                redirect_stdout(out):
            code = lc.main()
        return code, out.getvalue()

    def test_capture_and_show_command_are_read_only_and_save_takes_the_lock(self):
        controller = self.controller(LLAMA_SERVER_BIN=str(self.other_binary))
        captured = {'profile': lc.parse_server_command(self.live)[0], 'problems': [], 'reproduces_exactly': True,
                    'rebuilt_command': []}
        with patch.object(controller, 'transaction', side_effect=AssertionError('lock taken')), \
                patch.object(controller, 'capture_profile', return_value=captured), \
                patch.object(controller, 'models', return_value={'models': [{'model': str(self.gemma), 'projector': None}]}):
            code, output = self.run_main(['model-profile', '--capture'], controller)
            self.assertEqual(code, 0)
            self.assertNotIn('saved', json.loads(output))
            code, output = self.run_main(['model-profile', '--show-command', '--model', str(self.gemma)], controller)
            self.assertEqual(code, 0)
            self.assertFalse(json.loads(output)['started'])
            with self.assertRaisesRegex(AssertionError, 'lock taken'):
                self.run_main(['model-profile', '--capture', '--save'], controller)
        self.assertFalse(controller.profiles_path().exists())

    def test_save_refuses_a_capture_that_does_not_reproduce_exactly(self):
        controller = self.controller()
        captured = {'profile': lc.parse_server_command(self.live)[0], 'problems': [], 'reproduces_exactly': False,
                    'rebuilt_command': []}
        err = io.StringIO()
        with patch.object(controller, 'capture_profile', return_value=captured), patch('sys.stderr', err):
            code, _ = self.run_main(['model-profile', '--capture', '--save'], controller)
        self.assertEqual(code, 1)
        self.assertIn('does not reproduce the running command exactly', err.getvalue())
        self.assertFalse(controller.profiles_path().exists())


if __name__ == '__main__':
    unittest.main()
