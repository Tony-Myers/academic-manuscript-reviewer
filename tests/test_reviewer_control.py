"""Synthetic launcher/configuration contracts; no model inference or live service control."""
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import reviewer_lifecycle as lc
import shared_model_access as access
import model_server as ms
import review_configuration as config


class Control(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / 'project'; self.root.mkdir()
        self.store = self.root / 'store'; self.store.mkdir()
        # An explicitly configured (synthetic, never executed) llama-server: the
        # controller no longer picks one from PATH.
        self.binary = self.root / 'synthetic-llama-server'; self.binary.write_text('#!/bin/sh\nexit 1\n'); self.binary.chmod(0o755)
        self.controller = lc.Controller(self.root, {'REVIEWER_STORE': str(self.store), 'REVIEWER_DEV_STORE': str(self.store / 'dev'),
                                                    'LLAMA_SERVER_BIN': str(self.binary)})

    def record(self):
        return {'root': str(self.root), 'identity': {'pid': 2345, 'lstart': 'synthetic start', 'comm': 'python', 'command': '/synthetic/server.py'}}

    def test_ownership_requires_exact_checkout_start_executable_and_command(self):
        record = self.record()
        with patch.object(lc, 'process_identity', return_value=record['identity']):
            self.assertTrue(lc.owns(record, self.root))
            self.assertFalse(lc.owns(record, self.root / 'other'))
        for field in ['pid', 'lstart', 'comm', 'command']:
            changed = dict(record['identity']); changed[field] = 'replacement'
            with patch.object(lc, 'process_identity', return_value=changed):
                self.assertFalse(lc.owns(record, self.root))

    def test_unowned_process_never_receives_a_signal(self):
        with patch.object(lc, 'owns', return_value=False), patch.object(lc.os, 'kill') as kill:
            self.assertRaises(lc.ControlError, lc.terminate_owned, self.record(), self.root)
        kill.assert_not_called()

    def test_owned_shutdown_checks_again_before_escalation(self):
        with patch.object(lc, 'owns', side_effect=[True, False]), patch.object(lc.os, 'kill') as kill:
            lc.terminate_owned(self.record(), self.root, timeout=0)
        kill.assert_called_once_with(2345, signal.SIGTERM)

    def test_normal_and_development_are_distinct(self):
        a,b=self.controller.app(),self.controller.app(True)
        self.assertNotEqual(a['port'], b['port']); self.assertNotEqual(a['store'], b['store'])
        self.assertNotEqual(self.controller.record_path(a['kind']), self.controller.record_path(b['kind']))

    def test_external_app_on_port_is_not_stopped(self):
        with patch.object(lc, 'port_open', return_value=True), patch.object(lc, 'terminate_owned') as stop:
            self.assertRaises(lc.ControlError, self.controller.stop_app)
        stop.assert_not_called()

    def test_port_conflict_does_not_launch_or_kill(self):
        with patch.object(lc, 'port_open', return_value=True), patch.object(lc, 'get_json', return_value=None), patch.object(lc.subprocess, 'Popen') as launch:
            self.assertRaises(lc.ControlError, self.controller.start_app)
        launch.assert_not_called()

    def test_duplicate_confirmed_app_is_reused(self):
        with patch.object(lc, 'port_open', return_value=True), patch.object(lc, 'get_json', return_value={'checkout':str(self.root)}), patch.object(lc.subprocess, 'Popen') as launch:
            self.assertEqual(self.controller.start_app(), self.controller.app()['url'])
        launch.assert_not_called()

    def test_external_model_with_different_identity_is_preserved(self):
        with patch.object(lc, 'get_json', return_value={'model_path':'/external/model.gguf'}), patch.object(lc, 'terminate_owned') as stop:
            self.assertRaises(lc.ControlError, self.controller.start_model, '/selected/gemma.gguf')
        stop.assert_not_called()

    def test_existing_external_model_can_be_used_without_adoption(self):
        with patch.object(lc, 'get_json', return_value={'model_path':'/external/model.gguf'}), patch.object(self.controller, 'spawn') as spawn:
            self.controller.start_model('/external/model.gguf')
        spawn.assert_not_called(); self.assertIsNone(self.controller.record('model'))

    def test_external_model_unload_is_refused(self):
        with patch.object(lc, 'port_open', return_value=False), patch.object(lc.os, 'kill') as kill:
            self.assertRaises(lc.ControlError, self.controller.unload)
        kill.assert_not_called()

    def test_uncoordinated_old_app_blocks_model_changes(self):
        with patch.object(lc, 'port_open', return_value=True), patch.object(lc, 'get_json', return_value=None):
            self.assertRaises(lc.ControlError, self.controller.peers_idle)

    def test_either_instance_busy_blocks_model_changes(self):
        for busy_instance in [0,1]:
            replies=[{'checkout':str(self.root),'shared_model_coordination':True,'model_url':self.controller.url,'busy':i==busy_instance} for i in range(2)]
            with patch.object(lc, 'port_open', return_value=True), patch.object(lc, 'get_json', side_effect=replies):
                self.assertRaises(lc.ControlError, self.controller.peers_idle)

    def test_another_instance_switching_blocks_changes_but_the_requesting_instance_can_proceed(self):
        status={'checkout':str(self.root),'shared_model_coordination':True,'model_url':self.controller.url,'busy':False,'switching':True,'pid':3456}
        with patch.object(lc,'port_open',return_value=True),patch.object(lc,'get_json',return_value=status):
            self.assertRaises(lc.ControlError,self.controller.peers_idle)
            self.controller.peers_idle(caller_pid='3456')

    def test_matching_but_loading_external_model_does_not_start_application(self):
        with patch.object(lc,'get_json',side_effect=[{'model_path':'/external/model.gguf'},None]),patch.object(self.controller,'spawn') as spawn:
            self.assertRaises(lc.ControlError,self.controller.start_model,'/external/model.gguf')
        spawn.assert_not_called()

    def test_add_directory_is_explicit_and_does_not_change_environment(self):
        before=dict(self.controller.env)
        self.controller.add_directory(str(self.root))
        saved=json.loads((self.root/'run/reviewer-control.json').read_text())
        self.assertEqual(saved['model_directories'],[str(self.root)])
        self.assertEqual(before,self.controller.env)

    def test_owned_unresponsive_app_can_stop_without_touching_model(self):
        record=self.record()
        with patch.object(self.controller,'record',return_value=record),patch.object(lc,'owns',return_value=True),patch.object(lc,'terminate_owned') as stop,patch.object(lc,'get_json',return_value=None):
            self.controller.stop_app()
        # Graceful only: the controller never forces the reviewer to stop.
        stop.assert_called_once_with(record,self.root,timeout=20,escalate=False,label='reviewer application')

    def test_missing_store_does_not_create_a_substitute(self):
        self.assertRaises(lc.ControlError, self.controller.preflight_app, True)
        self.assertFalse((self.store/'dev').exists())

    def test_restart_preflight_failure_does_not_stop_any_process(self):
        with patch.object(lc, 'terminate_owned') as stop:
            self.assertRaises(lc.ControlError, self.controller.preflight_app, True)
        stop.assert_not_called()

    def test_missing_and_ambiguous_projectors(self):
        model=self.root/'models/gemma-4-Q8_0.gguf'; model.parent.mkdir(); model.write_bytes(b'GGUF synthetic')
        found=ms.model_file_details(model); self.assertIsNone(found['projector'])
        for name in ['mmproj-a.gguf','mmproj-b.gguf']:(model.parent/name).write_bytes(b'GGUF synthetic')
        self.assertEqual(ms.model_file_details(model)['projector_candidates'],2)
        with patch.object(lc,'get_json',return_value=None),patch.object(self.controller,'models',return_value={'models':[dict(model=str(model),**ms.model_file_details(model))]}),patch.object(self.controller,'spawn') as spawn:
            self.assertRaises(lc.ControlError,self.controller.start_model,str(model))
        spawn.assert_not_called()

    def test_mocked_gemma_load_uses_no_qwen_specific_server_flags(self):
        model=self.root/'gemma-4-Q8_0.gguf';model.write_bytes(b'GGUF synthetic')
        found={'model':str(model),'projector':None,'projector_candidates':0}
        with patch.object(lc,'get_json',side_effect=[None,{'model_path':str(model)},{'status':'ok'}]),patch.object(lc,'port_open',return_value=False),patch.object(self.controller,'models',return_value={'models':[found]}),patch.object(self.controller,'status',return_value={'applications':[]}),patch.object(self.controller,'spawn',return_value={}) as spawn:
            self.controller.start_model(str(model))
        command=spawn.call_args.args[1]
        self.assertIn(str(model),command)
        for flag in ['--lazy-mode','--image-min-tokens','--image-max-tokens','--chat-template-kwargs']:self.assertNotIn(flag,command)

    def test_failed_mocked_model_load_reports_failure_without_starting_app(self):
        model=self.root/'gemma-4-Q8_0.gguf';model.write_bytes(b'GGUF synthetic')
        found={'model':str(model),'projector':None,'projector_candidates':0}
        with patch.object(lc,'get_json',return_value=None),patch.object(lc,'port_open',return_value=False),patch.object(lc,'owns',return_value=False),patch.object(self.controller,'models',return_value={'models':[found]}),patch.object(self.controller,'status',return_value={'applications':[]}),patch.object(self.controller,'spawn',return_value={}):
            with self.assertRaisesRegex(lc.ControlError,'could not load'):self.controller.start_model(str(model))

    def test_gemma_split_qwen_and_embedding_discovery(self):
        modeldir=self.root.parent/'models';modeldir.mkdir()
        for name in ['gemma-4-Q8_0.gguf','Qwen-test-00001-of-00002.gguf','Qwen-test-00002-of-00002.gguf','bge-small-f16.gguf','nomic-embed-text.gguf']:(modeldir/name).write_bytes(b'GGUF synthetic')
        result=ms.scan_models(str(modeldir))
        self.assertEqual(len(result['models']),2)
        self.assertEqual(sorted(m['parts'] for m in result['models']),[1,2])
        self.assertEqual(len(result['excluded']),2)
        self.assertTrue(all(m['compatibility']=='unconfirmed' for m in result['models']))

    def test_model_directory_preferences_are_shared_with_browser(self):
        self.controller.add_directory(str(self.root))
        spec=ms.configured_model_directories(self.root,'/extra/models')
        self.assertIn(str(self.root.parent/'models'),spec);self.assertIn('/extra/models',spec);self.assertIn(str(self.root),spec)


class LegacyGuard(unittest.TestCase):
    def test_legacy_guard_refuses_unrecorded_and_reused_pids(self):
        import importlib.util
        path=Path(__file__).resolve().parents[1]/'scripts/guard_model_operation.py'
        spec=importlib.util.spec_from_file_location('amr_guard_fixture',path)
        guard=importlib.util.module_from_spec(spec);spec.loader.exec_module(guard)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch.object(guard,'process_identity',return_value=None):
                self.assertRaises(lc.ControlError,guard.verify_pid,1234,root)
            lc.write_json(root/'run/guard-process-1234.json',{'root':str(root),'identity':{'pid':1234,'lstart':'original','comm':'python','command':'synthetic'}})
            with patch.object(lc,'process_identity',return_value={'pid':1234,'lstart':'replacement','comm':'python','command':'synthetic'}):
                self.assertRaises(lc.ControlError,guard.verify_pid,1234,root)

    def test_control_sources_have_no_unsafe_launcher_or_download_commands(self):
        root=Path(__file__).resolve().parents[1]
        for relative in ['scripts/reviewer_control.applescript','scripts/reviewer_control.sh','app/reviewer_lifecycle.py']:
            text=(root/relative).read_text()
            for forbidden in ['pkill','xargs kill','llama-server -hf','tell application "Terminal"']:self.assertNotIn(forbidden,text)


class IsolatedProfile(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()/'project';self.root.mkdir()
        self.environment={'REVIEWER_PORT':'8091','REVIEWER_STORE':'/normal/store','REVIEWER_DEV_STORE':'/dev/store','REVIEWER_MODEL_URL':'http://127.0.0.1:9999'}
        self.controller=lc.Controller(self.root,self.environment,isolated=True)

    def test_configuration_is_explicit_and_normal_environment_unchanged(self):
        self.assertEqual(self.controller.app()['port'],8093)
        self.assertEqual(self.controller.app()['kind'],'isolated')
        self.assertEqual(self.controller.url,'http://127.0.0.1:8081')
        self.assertEqual(self.environment['REVIEWER_PORT'],'8091')
        normal=lc.Controller(self.root,self.environment)
        self.assertEqual(normal.app()['port'],8091)
        self.assertNotEqual(normal.run,self.controller.run)
        self.assertEqual(normal.shared_run,self.controller.shared_run)
        self.assertFalse(Path(self.controller.app()['store']).exists())

    def test_development_instance_access_is_rejected(self):
        self.assertRaises(lc.ControlError,self.controller.app,True)

    def test_model_start_switch_and_unload_are_prohibited(self):
        with patch.object(lc,'get_json',return_value=None),patch.object(self.controller,'spawn') as spawn,patch.object(lc,'terminate_owned') as stop:
            self.assertRaises(lc.ControlError,self.controller.start_model,None)
            self.assertRaises(lc.ControlError,self.controller.start_model,'/synthetic/gemma.gguf')
            self.assertRaises(lc.ControlError,self.controller.unload)
        spawn.assert_not_called();stop.assert_not_called()

    def test_ready_external_server_is_reused_without_process_control(self):
        with patch.object(lc,'get_json',return_value={'model_path':'/synthetic/Qwen.gguf'}),patch.object(self.controller,'spawn') as spawn:
            self.controller.start_model(None)
        spawn.assert_not_called()

    def test_isolated_status_only_reports_its_own_app_profile(self):
        with patch.object(lc,'port_open',return_value=False),patch.object(lc,'get_json',return_value=None):
            result=self.controller.status()
        self.assertEqual([a['address'] for a in result['applications']],['http://127.0.0.1:8093'])

    def test_connection_and_folder_changes_are_disabled(self):
        self.assertRaises(lc.ControlError,self.controller.connect,'http://127.0.0.1:9999')
        self.assertRaises(lc.ControlError,self.controller.add_directory,str(self.root))

    def test_missing_external_server_does_not_spawn_an_app_or_model(self):
        with patch.object(lc,'port_open',return_value=False),patch.object(lc,'get_json',return_value=None),patch.object(lc.subprocess,'run',return_value=type('Result',(),{'returncode':0})()),patch.object(self.controller,'spawn') as spawn:
            self.assertRaises(lc.ControlError,self.controller.start_app)
        spawn.assert_not_called()
        self.assertEqual(list(Path(self.controller.app()['store']).iterdir()),[])

    def test_false_vision_capability_is_unavailable_rather_than_unknown(self):
        result=config.resolve(model='Qwen.gguf',capability=False)
        self.assertIs(result['vision_capability'],False)
        self.assertIn('unavailable',result['vision_capability_description'])

    def test_true_vision_capability_is_labelled_as_server_reported(self):
        result=config.resolve(model='Qwen.gguf',capability=True)
        self.assertIn('server reports',result['vision_capability_description'])
        self.assertIn('recorded per review',result['vision_capability_description'])

    def test_candidate_builder_registers_separate_identities_and_keeps_installed_apps_untouched(self):
        root=Path(__file__).resolve().parents[1]
        script=(root/'scripts/build_reviewer_control.sh').read_text()
        self.assertIn('local.academicmanuscriptreviewer.control.isolated',script)
        self.assertIn('CFBundleIdentifier',script)
        self.assertNotIn('/Applications/',script)
        native=(root/'scripts/reviewer_control.applescript').read_text()
        self.assertIn('on run\n    activate',native)
        self.assertIn('set args to args & " --isolated"',native)


class SharedAccess(unittest.TestCase):
    def test_simultaneous_reviews_share_but_switch_requires_exclusive_access(self):
        with tempfile.TemporaryDirectory() as directory:
            with access.Lease('http://localhost:8081',directory=directory),access.Lease('http://127.0.0.1:8081',directory=directory):
                self.assertRaises(access.ModelBusy,access.Lease,'http://127.0.0.1:8081',True,directory)
            with access.Lease('http://127.0.0.1:8081',True,directory):
                self.assertRaises(access.ModelBusy,access.Lease,'http://localhost:8081',False,directory)

    def test_different_model_servers_have_separate_leases(self):
        with tempfile.TemporaryDirectory() as directory:
            with access.Lease('http://localhost:8081',True,directory),access.Lease('http://localhost:8181',True,directory):pass


class Configuration(unittest.TestCase):
    def test_established_remains_default_and_numbers_are_not_integrated(self):
        result=config.resolve(model='Qwen-synthetic.gguf',numerical_checks='1')
        self.assertEqual(result['pathway'],'current');self.assertFalse(result['numerical_checks'])

    def test_integrated_forces_medium_and_preserves_uncertainty_about_emission(self):
        result=config.resolve(pathway='integrated',thinking='0',effort='high',model='Qwen-synthetic.gguf')
        self.assertEqual(result['reasoning'],'Medium requested');self.assertTrue(result['can_start'])
        self.assertTrue(result['notes'])

    def test_gemma_does_not_inherit_qwen_reasoning_or_sampling(self):
        result=config.resolve(pathway='integrated',model='gemma-4-Q8_0.gguf')
        self.assertFalse(result['reasoning_controls_available']);self.assertFalse(result['can_start'])
        self.assertEqual(result['sampling'],'server/template defaults')

    def test_rejected_template_controls_disable_integrated_start(self):
        self.assertFalse(config.resolve(pathway='integrated',model='Qwen.gguf',template_controls=False)['can_start'])

    def test_vision_capability_request_and_usage_are_not_equated(self):
        result=config.resolve(model='Qwen.gguf',capability=True,vision='0')
        self.assertTrue(result['vision_capability']);self.assertFalse(result['vision_enabled'])
        self.assertNotIn('pages_examined',result)

    def test_actual_gemma_payload_omits_qwen_overrides(self):
        import llm_backend as backend
        model=backend.LlamaServerModel('gemma-4.gguf','http://unused.invalid')
        with patch.object(model,'_post_json',return_value={'choices':[{'message':{'content':'Synthetic answer'}}]}) as post:
            model.complete([{'role':'user','content':'Synthetic'}],50,backend.Sampler(),False)
        sent=post.call_args.args[1]
        # Gemma receives only the template's own off switch, never Qwen sampling or effort.
        self.assertEqual(sent['chat_template_kwargs'],{'enable_thinking':False})
        for key in ['temperature','top_p','top_k']:self.assertNotIn(key,sent)

    def test_effective_configuration_endpoint_resolves_saved_defaults_without_inference(self):
        import server
        from fastapi.testclient import TestClient
        props={'model_path':'/synthetic/Qwen-fixture.gguf','modalities':{'vision':True}}
        with patch.object(server,'ensure_model',return_value=None),patch.object(lc.socket.socket,'connect',side_effect=AssertionError('Live network prohibited')),patch.object(lc,'get_json',side_effect=lambda url: props if url.endswith('/props') else {'status':'ok'}),patch.object(server,'_identity_checked_model',return_value=None),patch.object(server.rp,'VISION_TABLES',False),TestClient(server.app) as client:
            result=client.get('/api/review/configuration?pathway=integrated&thinking=0&vision=0&numerical_checks=1').json()
        self.assertEqual(result['reasoning'],'Medium requested')
        self.assertEqual(result['model_state'],'loaded and available')
        self.assertTrue(result['numerical_checks']);self.assertFalse(result['vision_enabled'])

    def test_in_process_configuration_does_not_query_an_unrelated_model_server(self):
        import server
        with patch.object(server.ms,'connection_mode',return_value=server.ms.MODE_IN_PROCESS),patch.object(server,'MODEL_NAME','mlx-community/Qwen-synthetic'),patch.object(lc,'get_json',side_effect=AssertionError('No server query')):
            result=server._effective_review_configuration()
        self.assertTrue(result['can_start']);self.assertIn('in process',result['model_state'])

    def test_ui_keeps_methods_and_advanced_fields(self):
        text=(Path(__file__).resolve().parents[1]/'app/chat.html').read_text()
        for value in ['Established review — Multi-stage','Integrated review — Whole-manuscript','id="reviewAdvanced"','/api/review/configuration?','id="effectiveReviewConfiguration"']:self.assertIn(value,text)
        self.assertIn('<option value="current">',text)


if __name__=='__main__':unittest.main()
