"""Automatic model discovery, refresh, projectors and browser switching.

Independently authored for this release candidate. Every model "file" is a
few placeholder bytes in a temporary directory laid out like a Hugging Face
cache; the repository and file names imitate public model releases but no
model is downloaded, read beyond its first four bytes, or loaded. Process
control, sockets and the network are blocked; no manuscript or review
material is involved.
"""
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'app'))
import llm_backend as backend  # noqa: E402
import model_server as ms  # noqa: E402
import server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from test_model_switching import Base, Completed, URL, forbidden  # noqa: E402

PLACEHOLDER = b'GGUF placeholder for tests'


def put(path, data=PLACEHOLDER):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class HubLayout:
    """Builds models--org--name/{blobs,refs,snapshots/<rev>} folders, with
    snapshot entries as links into blobs as the hub client makes them."""

    def __init__(self, hub):
        self.hub = hub
        self.counter = 0

    def add(self, repo, relative, data=PLACEHOLDER, revision='rev1', main=True, link=True):
        repo_dir = self.hub / ('models--' + repo.replace('/', '--'))
        target = repo_dir / 'snapshots' / revision / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if main:
            put(repo_dir / 'refs' / 'main', revision.encode())
        if link:
            self.counter += 1
            blob = put(repo_dir / 'blobs' / f'blob{self.counter:04d}', data)
            target.symlink_to(os.path.relpath(blob, target.parent))
        else:
            put(target, data)
        return target


class DiscoveryBase(Base):
    def setUp(self):
        super().setUp()
        self.hub = self.root / 'hub'
        self.stack.enter_context(patch.object(server, 'ROOT_DIR', self.root / 'project'))
        self.layout = HubLayout(self.hub)
        # Discovery reads files; it must never start a process.
        self.stack.enter_context(patch.object(subprocess, 'run', side_effect=forbidden))

    def labels(self, refresh=True):
        return [m['label'] for m in server.installed_model_choices(refresh=refresh)]

    def by_label(self, label):
        for item in server.installed_model_choices(refresh=True):
            if item['label'] == label:
                return item
        self.fail(f'{label} not offered')


class HuggingFaceDiscovery(DiscoveryBase):
    def build_three(self):
        gemma = self.layout.add('ggml-org/gemma-3-12b-it-GGUF', 'gemma-3-12b-it-Q4_K_M.gguf')
        self.layout.add('ggml-org/gemma-3-12b-it-GGUF', 'mmproj-model-f16.gguf')
        qwen = self.layout.add('unsloth/Qwen3.8-27B-GGUF', 'Qwen3.8-27B-UD-Q4_K_XL.gguf')
        flash = [self.layout.add('unsloth/Qwen3.8-Flash-Next-GGUF',
                                 f'UD-Q4_K_XL/Qwen3.8-Flash-Next-UD-Q4_K_XL-{n:05d}-of-00003.gguf')
                 for n in (1, 2, 3)]
        return gemma, qwen, flash

    def test_gemma_flash_next_and_qwen_are_discovered_without_configuration(self):
        gemma, qwen, flash = self.build_three()
        models = {m['label']: m for m in server.installed_model_choices(refresh=True)}
        self.assertIn('gemma-3-12b-it-Q4_K_M', models)
        self.assertIn('Qwen3.8-27B-UD-Q4_K_XL', models)
        self.assertIn('Qwen3.8-Flash-Next-UD-Q4_K_XL (3 parts)', models)
        g = models['gemma-3-12b-it-Q4_K_M']
        self.assertEqual(g['model'], str(gemma))          # the snapshot path, not the blob
        self.assertEqual(g['repo'], 'ggml-org/gemma-3-12b-it-GGUF')
        self.assertEqual(g['source'], ms.SOURCE_HF)
        self.assertEqual(g['projector_name'], 'mmproj-model-f16.gguf')
        self.assertEqual(g['vision'], ms.VISION_UNVERIFIED)
        f = models['Qwen3.8-Flash-Next-UD-Q4_K_XL (3 parts)']
        self.assertEqual(f['model'], str(flash[0]))
        self.assertEqual(f['parts'], 3)
        q = models['Qwen3.8-27B-UD-Q4_K_XL']
        self.assertEqual(q['model'], str(qwen))
        self.assertEqual(q['vision'], ms.VISION_UNAVAILABLE)  # no projector: never assumed
        self.assertIsNone(q['projector'])
        self.assertFalse(any('mmproj' in label.lower() for label in models))

    def test_hub_search_can_be_turned_off(self):
        self.build_three()
        self.stack.enter_context(patch.dict(os.environ, {'QWEN_DISCOVER_HF_CACHE': '0'}))
        # Built-in aliases point at real cache paths; on a machine that has
        # those models they are (correctly) listed, so exclude them here.
        self.stack.enter_context(patch.object(server, 'MODEL_CHOICES', []))
        self.assertEqual(self.labels(), ['alpha-synthetic', 'beta-synthetic'])

    def test_the_home_directory_is_not_scanned(self):
        put(self.root / 'home' / 'Downloads' / 'stray-synthetic.gguf')
        self.stack.enter_context(patch.object(Path, 'home', return_value=self.root / 'home'))
        self.assertNotIn('stray-synthetic', self.labels())

    def test_folders_beyond_the_depth_limit_and_hidden_folders_are_not_walked(self):
        put(self.root / 'dirs' / 'a' / 'b' / 'c' / 'd' / 'e' / 'too-deep-synthetic.gguf')
        put(self.root / 'dirs' / '.hidden' / 'hidden-synthetic.gguf')
        put(self.root / 'dirs' / 'a' / 'shallow-synthetic.gguf')
        self.stack.enter_context(patch.dict(os.environ, {'LLAMA_MODEL_DIRS': str(self.root / 'dirs')}))
        labels = self.labels()
        self.assertIn('shallow-synthetic', labels)
        self.assertNotIn('too-deep-synthetic', labels)
        self.assertNotIn('hidden-synthetic', labels)

    def test_weights_are_never_read_beyond_the_header(self):
        self.build_three()
        reads = []
        real_open = open

        class Counting:
            def __init__(self, handle):
                self.handle = handle

            def read(self, n=-1):
                reads.append(n)
                return self.handle.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.handle.close()
                return False

        def counting_open(file, mode='r', *args, **kwargs):
            handle = real_open(file, mode, *args, **kwargs)
            if 'b' in mode and str(file).endswith('.gguf'):
                return Counting(handle)
            return handle
        with patch('builtins.open', side_effect=counting_open):
            server.installed_model_choices(refresh=True)
        self.assertTrue(reads)
        self.assertTrue(all(0 < n <= 4 for n in reads), reads)


class MultipartAndProjectors(DiscoveryBase):
    def test_split_model_is_one_entry_and_a_missing_part_is_explained(self):
        folder = self.root / 'dirs'
        for n in (1, 2, 3):
            put(folder / f'zeta-synthetic-{n:05d}-of-00003.gguf')
        for n in (1, 3):
            put(folder / f'eta-synthetic-{n:05d}-of-00003.gguf')
        put(folder / 'theta-synthetic-00002-of-00002.gguf')       # first part never arrived
        self.stack.enter_context(patch.dict(os.environ, {'LLAMA_MODEL_DIRS': str(folder)}))
        listing = server.model_listing(refresh=True)
        labels = [m['label'] for m in listing['models']]
        self.assertEqual(labels.count('zeta-synthetic (3 parts)'), 1)
        self.assertFalse(any(label.startswith('eta-synthetic') for label in labels))
        reasons = {e['label']: e['reason'] for e in listing['excluded']}
        self.assertEqual(reasons['eta-synthetic'], 'incomplete: 1 of 3 parts missing')
        self.assertEqual(reasons['theta-synthetic'], 'incomplete: first part missing')

    def test_projectors_are_never_models_and_only_adjacent_ones_are_used(self):
        folder = self.root / 'dirs'
        put(folder / 'iota' / 'iota-synthetic.gguf')
        put(folder / 'iota' / 'mmproj-iota-synthetic-f16.gguf')
        put(folder / 'kappa' / 'kappa-synthetic.gguf')
        put(folder / 'mmproj-unrelated-synthetic.gguf')          # above kappa's folder, not kappa's
        self.stack.enter_context(patch.dict(os.environ, {'LLAMA_MODEL_DIRS': str(folder)}))
        iota, kappa = self.by_label('iota-synthetic'), self.by_label('kappa-synthetic')
        self.assertEqual(iota['projector_name'], 'mmproj-iota-synthetic-f16.gguf')
        self.assertIsNone(kappa['projector'])
        self.assertEqual(kappa['vision'], ms.VISION_UNAVAILABLE)
        self.assertFalse(any('mmproj' in label for label in self.labels()))

    def test_projector_above_a_split_model_is_found_inside_one_snapshot_only(self):
        repo = 'unsloth/Qwen3.8-Flash-Next-GGUF'
        first = self.layout.add(repo, 'Q4/flash-synthetic-00001-of-00002.gguf')
        self.layout.add(repo, 'Q4/flash-synthetic-00002-of-00002.gguf')
        self.layout.add(repo, 'mmproj-F16.gguf')
        put(self.hub / 'mmproj-outside-synthetic.gguf')
        found = ms.find_projector(first)
        self.assertEqual(Path(found['path']).name, 'mmproj-F16.gguf')
        self.assertFalse(found['adjacent'])
        lone = self.layout.add('unsloth/lone-synthetic-GGUF', 'Q4/lone-synthetic.gguf')
        self.assertIsNone(ms.find_projector(lone)['path'])          # never taken from outside the snapshot

    def test_unusable_projector_is_skipped_and_several_are_reported(self):
        folder = self.root / 'dirs' / 'lambda'
        model = put(folder / 'lambda-synthetic.gguf')
        put(folder / 'mmproj-a-synthetic.gguf', b'')              # empty: an interrupted download
        put(folder / 'mmproj-b-synthetic.gguf')
        put(folder / 'mmproj-c-synthetic.gguf')
        details = ms.model_file_details(model)
        self.assertEqual(details['projector_name'], 'mmproj-b-synthetic.gguf')
        self.assertIn('2 projectors were found', details['vision_detail'])


class DuplicatesAndBrokenFiles(DiscoveryBase):
    def test_one_file_reached_several_ways_is_listed_once(self):
        target = self.layout.add('ggml-org/gemma-3-12b-it-GGUF', 'gemma-3-12b-it-Q4_K_M.gguf')
        snapshot = target.parent
        spec = os.pathsep.join([str(snapshot), str(snapshot), str(self.hub)])
        self.stack.enter_context(patch.dict(os.environ, {'LLAMA_MODEL_DIRS': spec}))
        self.assertEqual(self.labels().count('gemma-3-12b-it-Q4_K_M'), 1)

    def test_older_revisions_do_not_duplicate_and_refs_main_wins(self):
        repo = 'unsloth/Qwen3.8-27B-GGUF'
        old = self.layout.add(repo, 'Qwen3.8-27B-UD-Q4_K_XL.gguf', revision='aaa111', main=False)
        new = self.layout.add(repo, 'Qwen3.8-27B-UD-Q4_K_XL.gguf', revision='bbb222', main=True)
        only_old = self.layout.add(repo, 'Qwen3.8-27B-Q8_0.gguf', revision='aaa111', main=False)
        os.utime(new.parent, (1, 1))                              # older folder time; refs/main still wins
        paths = [m['model'] for m in server.installed_model_choices(refresh=True)]
        self.assertIn(str(new), paths)
        self.assertNotIn(str(old), paths)
        self.assertIn(str(only_old), paths)                       # a file only in an older revision stays

    def test_same_file_name_in_two_places_gets_a_distinguishing_label(self):
        put(self.root / 'dirs' / 'one' / 'mu-synthetic.gguf')
        put(self.root / 'dirs' / 'two' / 'mu-synthetic.gguf', b'GGUF different bytes')
        self.stack.enter_context(patch.dict(os.environ, {'LLAMA_MODEL_DIRS': str(self.root / 'dirs')}))
        labels = self.labels()
        self.assertIn('mu-synthetic [one]', labels)
        self.assertIn('mu-synthetic [two]', labels)

    def test_incomplete_and_unreadable_files_are_explained_not_offered(self):
        link = self.layout.add('ggml-org/broken-synthetic-GGUF', 'nu-synthetic.gguf')
        os.unlink(os.path.realpath(link))                          # blob gone: link left behind
        folder = self.root / 'dirs'
        put(folder / 'xi-synthetic.gguf', b'')
        put(folder / 'omicron-synthetic.gguf', b'not a model at all')
        locked = put(folder / 'pi-synthetic.gguf')
        sealed = folder / 'sealed'
        put(sealed / 'rho-synthetic.gguf')
        missing = self.root / 'no-such-folder'
        spec = os.pathsep.join([str(folder), str(missing)])
        self.stack.enter_context(patch.dict(os.environ, {'LLAMA_MODEL_DIRS': spec}))
        unprivileged = hasattr(os, 'geteuid') and os.geteuid() != 0
        if unprivileged:
            locked.chmod(0)
            sealed.chmod(0)
            self.addCleanup(locked.chmod, 0o644)
            self.addCleanup(sealed.chmod, 0o755)
        listing = server.model_listing(refresh=True)              # must not raise
        labels = [m['label'] for m in listing['models']]
        reasons = {e['label']: e['reason'] for e in listing['excluded']}
        for name in ('nu-synthetic', 'xi-synthetic', 'omicron-synthetic'):
            self.assertNotIn(name, labels)
        self.assertEqual(reasons['nu-synthetic'], 'incomplete download: the cached file is missing')
        self.assertEqual(reasons['xi-synthetic'], 'incomplete: empty or truncated file')
        self.assertEqual(reasons['omicron-synthetic'], 'not a GGUF file (header missing)')
        self.assertEqual(reasons['no-such-folder'], 'configured directory not found')
        if unprivileged:
            self.assertNotIn('pi-synthetic', labels)
            self.assertIn('not readable', reasons['pi-synthetic'])
            self.assertNotIn('rho-synthetic', labels)

    def test_incomplete_built_in_model_is_not_offered(self):
        first = put(self.root / 'builtin' / 'sigma-synthetic-00001-of-00002.gguf')
        choices = [{'id': 'sigma', 'label': 'Sigma synthetic', 'model': str(first), 'aliases': []}]
        self.stack.enter_context(patch.object(server, 'MODEL_CHOICES', choices))
        listing = server.model_listing(refresh=True)
        self.assertNotIn('Sigma synthetic', [m['label'] for m in listing['models']])
        reasons = {e['label']: e['reason'] for e in listing['excluded']}
        self.assertEqual(reasons['Sigma synthetic'], 'incomplete: 1 of 2 parts missing')


class CachingAndRefresh(DiscoveryBase):
    def test_results_are_cached_until_refresh_and_a_new_model_appears_then(self):
        folder = self.root / 'dirs'
        put(folder / 'tau-synthetic.gguf')
        self.stack.enter_context(patch.dict(os.environ, {'LLAMA_MODEL_DIRS': str(folder)}))
        calls = []
        real = ms.scan_models

        def counted(*args, **kwargs):
            calls.append(1)
            return real(*args, **kwargs)
        with patch.object(ms, 'scan_models', side_effect=counted), TestClient(server.app) as client:
            first = client.get('/api/models/aliases').json()
            put(folder / 'upsilon-synthetic.gguf')                # downloaded while the app runs
            again = client.get('/api/models/aliases').json()
            refreshed = client.post('/api/models/refresh').json()
        self.assertEqual(len(calls), 2)                            # one scan, then the refresh
        self.assertIn('tau-synthetic', [m['label'] for m in first['models']])
        self.assertNotIn('upsilon-synthetic', [m['label'] for m in again['models']])
        self.assertIn('upsilon-synthetic', [m['label'] for m in refreshed['models']])
        self.assertEqual(first['mode'], 'managed')
        self.assertTrue(refreshed['scanned_at'])
        self.assertIn(str(folder), refreshed['searched'])

    def test_changing_the_configured_directories_rescans(self):
        put(self.root / 'one' / 'phi-synthetic.gguf')
        put(self.root / 'two' / 'chi-synthetic.gguf')
        self.stack.enter_context(patch.dict(os.environ, {'LLAMA_MODEL_DIRS': str(self.root / 'one')}))
        self.assertIn('phi-synthetic', self.labels(refresh=False))
        os.environ['LLAMA_MODEL_DIRS'] = str(self.root / 'two')
        self.assertIn('chi-synthetic', self.labels(refresh=False))

    def test_refresh_is_allowed_while_a_model_loads_and_changes_nothing(self):
        self.assertTrue(server.model_switch.begin(str(self.beta)))
        with TestClient(server.app) as client:
            reply = client.post('/api/models/refresh')
        self.assertEqual(reply.status_code, 200)
        self.assertTrue(server.model_switch.busy())
        self.assertEqual(server.MODEL_NAME, str(self.alpha))


class BrowserSwitching(DiscoveryBase):
    def gemma(self):
        model = self.layout.add('ggml-org/gemma-3-12b-it-GGUF', 'gemma-3-12b-it-Q4_K_M.gguf')
        projector = self.layout.add('ggml-org/gemma-3-12b-it-GGUF', 'mmproj-model-f16.gguf')
        return model, projector

    def switch_to(self, target, outcome):
        commands = []

        def run(command, **kwargs):
            commands.append(command)
            return outcome
        handle = backend.LlamaServerModel(str(target), base_url=URL)
        self.load.side_effect = None
        self.load.return_value = (handle, backend.GGUFTokenizer(str(target)))
        self.serve({'/health': {'status': 'ok'}, '/props': {'model_path': str(target)}})
        with patch.object(subprocess, 'run', side_effect=run), \
                patch.object(backend, 'served_model_name', return_value=target.name), \
                TestClient(server.app) as client:
            started = client.post('/api/server/restart', json={'model': str(target)})
            snapshot = self.wait_for_switch() if started.status_code == 200 else None
            aliases = client.get('/api/models/aliases').json()
        return started, snapshot, commands, aliases

    def test_discovered_model_switch_names_its_projector_and_is_remembered(self):
        model, projector = self.gemma()
        started, snapshot, commands, aliases = self.switch_to(
            model, Completed(0, '=== Model loaded: gemma-3-12b-it-Q4_K_M.gguf ===\n'))
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(snapshot['state'], 'loaded')
        self.assertIn('--mmproj', commands[0])
        self.assertEqual(commands[0][commands[0].index('--mmproj') + 1], str(projector))
        self.assertEqual(server.MODEL_NAME, str(model))
        self.assertEqual(aliases['last_selected'], str(model))
        self.assertEqual(aliases['current_model'], str(model))
        self.assertEqual(len([m for m in aliases['models'] if m['model'] == str(model)]), 1)

    def test_model_without_projector_is_started_without_one(self):
        started, snapshot, commands, _ = self.switch_to(
            self.beta, Completed(0, '=== Model loaded: beta-synthetic.gguf ===\n'))
        self.assertEqual(snapshot['state'], 'loaded')
        self.assertNotIn('--mmproj', commands[0])

    def test_failed_switch_is_not_remembered_and_is_reported_as_failed(self):
        model, _ = self.gemma()
        started, snapshot, _, aliases = self.switch_to(
            model, Completed(1, 'ERROR: llama-server exited during startup.\n'))
        self.assertEqual(snapshot['state'], 'failed')
        self.assertEqual(aliases['last_selected'], '')
        self.assertEqual(server.MODEL_NAME, str(self.alpha))
        with TestClient(server.app) as client:
            status = client.get('/api/server/status').json()
        self.assertEqual(status['model_state'], 'failed')

    def test_remembered_model_is_reported_but_never_loaded(self):
        ms.remember_model(server._last_model_record(), str(self.beta))
        with TestClient(server.app) as client:
            aliases = client.get('/api/models/aliases').json()
        self.assertEqual(aliases['last_selected'], str(self.beta))
        self.assertEqual(aliases['current_model'], str(self.alpha))
        self.assertFalse(server.model_switch.busy())
        self.load.assert_not_called()

    def test_remembering_can_be_turned_off_and_a_bad_record_is_ignored(self):
        record = server._last_model_record()
        put(record, b'{not json')
        self.assertEqual(ms.remembered_model(record), '')
        self.stack.enter_context(patch.dict(os.environ, {'QWEN_LAST_MODEL_RECORD': 'off'}))
        self.assertIsNone(server._last_model_record())
        self.assertFalse(ms.remember_model(None, str(self.beta)))

    def test_incomplete_split_model_is_refused_before_anything_is_stopped(self):
        first = put(self.root / 'models' / 'omega-synthetic-00001-of-00002.gguf')
        with TestClient(server.app) as client:
            reply = client.post('/api/server/restart', json={'model': str(first)})
        self.assertEqual(reply.status_code, 409)
        self.assertIn('1 of 2 parts missing', reply.json()['error'])
        self.assertFalse(server.model_switch.busy())

    def test_two_switch_requests_at_once_start_one_switch(self):
        gate, commands = threading.Event(), []

        def run(command, **kwargs):
            commands.append(command)
            gate.wait(5)
            return Completed(0, '=== Model loaded: beta-synthetic.gguf ===\n')
        handle = backend.LlamaServerModel(str(self.beta), base_url=URL)
        self.load.side_effect = None
        self.load.return_value = (handle, backend.GGUFTokenizer(str(self.beta)))
        self.serve({'/health': {'status': 'ok'}, '/props': {'model_path': str(self.beta)}})
        with patch.object(subprocess, 'run', side_effect=run), \
                patch.object(backend, 'served_model_name', return_value='beta-synthetic.gguf'), \
                TestClient(server.app) as client:
            first = client.post('/api/server/restart', json={'model': str(self.beta)})
            second = client.post('/api/server/restart', json={'model': str(self.alpha)})
            during = client.get('/api/server/status').json()
            gate.set()
            self.wait_for_switch()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 409)
        self.assertEqual(during['model_state'], 'loading')        # never "ready" early
        self.assertEqual(len(commands), 1)


class ExternalServerProtection(DiscoveryBase):
    def setUp(self):
        super().setUp()
        self.mode('external')
        self.stack.enter_context(patch.object(server, 'MODEL_NAME', 'llama-server'))
        self.serve({'/health': {'status': 'ok'},
                    '/props': {'model_path': '/srv/models/gamma-synthetic.gguf'},
                    '/v1/models': {'data': [{'id': 'gamma-synthetic'}]}})

    def test_external_server_is_never_stopped_and_the_user_is_given_the_command(self):
        model = self.layout.add('ggml-org/gemma-3-12b-it-GGUF', 'gemma 3 spaced-synthetic.gguf')
        projector = self.layout.add('ggml-org/gemma-3-12b-it-GGUF', 'mmproj-model-f16.gguf')
        with TestClient(server.app) as client:
            aliases = client.get('/api/models/aliases').json()
            reply = client.post('/api/server/restart', json={'model': str(model)})
        self.assertEqual(reply.status_code, 409)
        body = reply.json()
        self.assertIn('external', body['error'])
        self.assertIn(f"--model '{model}'", body['manual_command'])   # quoted: the path has spaces
        self.assertIn(f'--mmproj {projector}', body['manual_command'])
        self.assertTrue(body['manual_command'].startswith('./start_llama_server.sh '))
        offered = [m for m in aliases['models'] if m['model'] == str(model)]
        self.assertEqual(len(offered), 1)
        self.assertEqual(offered[0]['external_command'], body['manual_command'])
        self.assertFalse(aliases['restart_available'])
        self.assertFalse(server.model_switch.busy())


if __name__ == '__main__':
    unittest.main()
