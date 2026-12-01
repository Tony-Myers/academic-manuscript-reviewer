"""Small local launcher controller. Never adopts an unrecorded process.

Records include process start time, exact command/executable and checkout.
Model operations require a cross-process exclusive lease and peer readiness.
No model download or inference endpoint is used here.
"""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import model_server as catalogue
from shared_model_access import Lease, ModelBusy

ROOT = Path(__file__).resolve().parents[1]


class ControlError(RuntimeError):
    pass


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return default
    except (ValueError, OSError) as exc:
        raise ControlError(f'Cannot read configuration/ownership record {Path(path).name}: {exc}')


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, indent=2))
    os.chmod(temp, 0o600)
    temp.replace(path)


def get_json(url):
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return json.load(response)
    except (OSError, ValueError):
        return None


# ps formats the start time by locale ("Thu Nov 26" in C, "Thu 26 Nov" in en_GB),
# so identity is always read in the C locale; otherwise a record written from
# the launcher app could never be verified from Terminal, or the reverse.
_PS_ENV = dict(os.environ, LC_ALL='C', LANG='C')


def process_identity(pid):
    """Read actual identity; a reused PID or changed executable cannot match."""
    result = {'pid': int(pid)}
    for field in ('lstart', 'comm', 'command', 'stat'):
        p = subprocess.run(['ps', '-p', str(pid), '-o', field + '='], capture_output=True, text=True, env=_PS_ENV)
        value = p.stdout.strip()
        if p.returncode or not value or (field == 'stat' and value.startswith('Z')):
            return None
        if field != 'stat':
            result[field] = value
    return result


def owns(record, root=ROOT):
    if not record or record.get('root') != str(Path(root).resolve()):
        return False
    return process_identity(record.get('identity', {}).get('pid', 0)) == record.get('identity')


def terminate_owned(record, root=ROOT, timeout=10, escalate=True, label='process'):
    if not owns(record, root):
        raise ControlError('Ownership cannot be confirmed; the process has been left alone.')
    pid = record['identity']['pid']
    os.kill(pid, signal.SIGTERM)
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if not owns(record, root):
            return
        time.sleep(.1)
    if not escalate:
        # Graceful only: never forced. The caller reports it as still running.
        raise ControlError(f'The {label} (pid {pid}) did not stop within {timeout} seconds of a graceful stop '
                           'request. It is still running and was not forced.')
    # Verify again immediately before escalation; never signal a replacement PID.
    if owns(record, root):
        os.kill(pid, signal.SIGKILL)
    else:
        return
    time.sleep(.1)
    if owns(record, root):
        raise ControlError('Owned process has not stopped; inspect the launcher log.')


def port_open(host, port):
    try:
        with socket.create_connection((host, int(port)), timeout=.3):
            return True
    except OSError:
        return False


def local_environment(root):
    env = dict(os.environ)
    path = root / 'local.env'
    if path.exists():
        # Same trusted local configuration as the existing shell launchers.
        p = subprocess.run(['/bin/bash', '-c', 'set -a; source "$1" >/dev/null; env -0', '_', str(path)],
                           capture_output=True, check=True)
        env.update(dict(item.split('=', 1) for item in p.stdout.decode().split('\0') if '=' in item))
    env['PATH'] = '/opt/homebrew/bin:/usr/local/bin:' + env.get('PATH', '')
    return env



# Launch profiles. A model server is started with an explicit, per-model
# configuration: the executable, projector, context size, GPU layers and
# extra flags recorded for that exact model file. Nothing is inferred from a
# model's family or name, and no executable is picked from PATH.
PROFILE_FILE = 'model-launch-profiles.json'
_CONTROLLED_FLAGS = {'--model', '-m', '--mmproj', '-mm', '--host', '--port', '--ctx-size', '-c',
                     '--n-gpu-layers', '-ngl', '--gpu-layers'}
_VALUE_FLAGS = {'--model', '-m', '--mmproj', '-mm', '--host', '--port', '--ctx-size', '-c',
                '--n-gpu-layers', '-ngl', '--gpu-layers'}


def _executable(path):
    return bool(path) and os.path.isabs(path) and os.path.isfile(path) and os.access(path, os.X_OK)


def validate_profile(profile):
    """Problems with a launch profile, or [] when it can be used as written."""
    problems = []
    if not isinstance(profile, dict):
        return ['profile is not an object']
    if not _executable(profile.get('binary', '')):
        problems.append('executable is not an absolute path to an executable file')
    if not profile.get('model') or not os.path.isfile(profile['model']):
        problems.append('model file not found')
    projector = profile.get('projector')
    if projector and not os.path.isfile(projector):
        problems.append('projector file not found')
    for key in ('ctx_size', 'n_gpu_layers'):
        if not isinstance(profile.get(key), int) or profile[key] < 0:
            problems.append(f'{key} must be a non-negative whole number')
    extra = profile.get('extra_args', [])
    if not isinstance(extra, list) or not all(isinstance(a, str) for a in extra):
        problems.append('extra_args must be a list of strings')
    elif any(a.split('=', 1)[0] in _CONTROLLED_FLAGS for a in extra):
        problems.append('extra_args may not set the model, projector, address, context size or GPU layers')
    return problems


def profile_command(profile, host, port):
    """The command for a profile, in the same order as a captured command line."""
    command = [profile['binary'], '--model', profile['model']]
    if profile.get('projector'):
        command += ['--mmproj', profile['projector']]
    command += ['--host', host, '--port', str(port), '--ctx-size', str(profile['ctx_size']),
                '--n-gpu-layers', str(profile['n_gpu_layers'])]
    return command + list(profile.get('extra_args', []))


def parse_server_command(argv):
    """A launch profile read from a running llama-server's command line; nothing is executed."""
    import shlex
    args = shlex.split(argv) if isinstance(argv, str) else list(argv)
    if not args or 'llama-server' not in Path(args[0]).name:
        raise ControlError('The process on the model port is not a llama-server command.')
    values, extra, i = {}, [], 1
    while i < len(args):
        arg = args[i]
        name, _, inline = arg.partition('=')
        if name in _VALUE_FLAGS:
            if inline:
                values[name] = inline
                i += 1
            elif i + 1 < len(args):
                values[name] = args[i + 1]
                i += 2
            else:
                raise ControlError(f'The running command ends without a value for {name}.')
            continue
        extra.append(arg)
        i += 1
    get = lambda *names: next((values[n] for n in names if n in values), None)
    try:
        profile = {'binary': args[0], 'model': get('--model', '-m'), 'projector': get('--mmproj', '-mm'),
                   'ctx_size': int(get('--ctx-size', '-c') or 0), 'n_gpu_layers': int(get('--n-gpu-layers', '-ngl', '--gpu-layers') or 0),
                   'extra_args': extra}
    except ValueError:
        raise ControlError('The running command has a non-numeric context size or GPU-layer count.')
    host, port = get('--host') or '127.0.0.1', get('--port')
    return profile, host, port, args


# Model-management permission. One decision, used by the native launcher and
# by every reviewer application's browser page, so both give the same answer
# and the same explanation. Facts are gathered by Controller.management_facts;
# this function only decides.
INSTANCE_LABELS = {'normal': 'normal', 'dev': 'development', 'isolated': 'isolated test'}
MSG_ISOLATED = ('Model switching is disabled in the isolated test instance. It always uses the existing '
                'model server and never changes it.')
MSG_REMOTE = 'The model server is not on this computer, so it is never started, stopped or replaced from here.'
MSG_EXTERNAL = ('The model server is externally managed: it was started outside this launcher, so its ownership '
                'cannot be verified and it is never stopped or replaced from here. To switch models here, stop that server where it was started, '
                'then start the reviewer from the launcher with the model you want; the launcher will then own the '
                'model server.')
MSG_NONE = ('No model server is running, so there is nothing to switch. Start the reviewer from the launcher '
            'with a selected model.')
MSG_LOADING = ('The model server is loading or not responding. Wait until it reports a loaded model before '
               'switching.')
MSG_SERVICE = ('This model server was started by the service script (qwen_service.sh), not by the launcher. '
               'Switch it from a reviewer page started by that script, or stop it with that script and start '
               'the reviewer from the launcher.')
MSG_CONNECTED = ('The {label} reviewer application is also connected to the model server. Stop it before '
                 'switching models; connected applications are not switched, even when idle.')
MSG_LAUNCHER_RUNNING = ('The {label} reviewer application is running. Stop it before switching models from the '
                        'launcher, or use Switch Model Server in its browser page.')
MSG_UNCOORDINATED = ('This application is running a version without shared-model coordination. Restart it on '
                     'the current version (an authorised restart) before switching models.')
MSG_BUSY = ('A manuscript appraisal or other model work is running in this application. Wait for it to finish, '
            'or cancel it, before switching models.')
MSG_SWITCHING = 'A model switch is already in progress.'
MSG_URL = ('This application uses a different model-server address from the launcher, so coordinated switching '
           'cannot be confirmed.')
MSG_UNKNOWN_REQUESTER = ('This application is not running as a recognised reviewer instance, so it cannot '
                         'coordinate model switching.')
MSG_REQUESTER_STOPPED = 'The requesting reviewer application is not running.'


def decide_model_management(facts, isolated=False, requester=None, requester_detail=None, caller_pid=None):
    """
    Whether the model server may be switched, for the launcher (requester None)
    or for one running reviewer application (requester 'normal', 'dev' or
    'isolated'). Switching is allowed only for a model server whose process
    ownership has been verified, with no other reviewer application connected
    and no model work running. Never relaxed for convenience.
    """
    owner = facts.get('owner')
    if owner == 'controller':
        management = 'owned'
    elif owner == 'service':
        management = 'service'
    elif facts.get('reachable'):
        management = 'external'
    else:
        management = 'none'
    result = {'allowed': False, 'reason': '', 'management': management,
              'executor': None, 'requester': requester}

    def refuse(reason):
        result['reason'] = reason
        return result

    if isolated or requester == 'isolated':
        return refuse(MSG_ISOLATED)
    if requester is not None and requester not in ('normal', 'dev'):
        return refuse(MSG_UNKNOWN_REQUESTER)
    if not facts.get('local'):
        return refuse(MSG_REMOTE)
    if management == 'external':
        return refuse(MSG_EXTERNAL)
    if management == 'none':
        return refuse(MSG_NONE)
    if not facts.get('healthy'):
        return refuse(MSG_LOADING)
    if management == 'service' and requester is None:
        return refuse(MSG_SERVICE)
    connected = facts.get('connected') or {}
    for instance in ('normal', 'dev', 'isolated'):
        if instance == requester or not connected.get(instance):
            continue
        template = MSG_LAUNCHER_RUNNING if requester is None and instance != 'isolated' else MSG_CONNECTED
        return refuse(template.format(label=INSTANCE_LABELS[instance]))
    if requester is not None:
        if not connected.get(requester):
            return refuse(MSG_REQUESTER_STOPPED)
        detail = requester_detail
        if not detail or detail.get('checkout') != facts.get('checkout') or not detail.get('shared_model_coordination'):
            return refuse(MSG_UNCOORDINATED)
        if str(detail.get('model_url', '')).rstrip('/') != str(facts.get('url', '')).rstrip('/'):
            return refuse(MSG_URL)
        if detail.get('busy'):
            return refuse(MSG_BUSY)
        if detail.get('switching') and (caller_pid is None or str(detail.get('pid')) != str(caller_pid)):
            return refuse(MSG_SWITCHING)
    result['allowed'] = True
    result['executor'] = 'controller' if management == 'owned' else 'service'
    return result


class Controller:
    def __init__(self, root=ROOT, env=None, isolated=False):
        self.root = Path(root).resolve()
        self.env = local_environment(self.root) if env is None else dict(env)
        self.isolated = isolated
        self.shared_run = self.root / 'run'
        self.isolated_root = self.root / 'local_results/launcher-isolated'
        self.run = self.isolated_root / 'control' if isolated else self.shared_run
        if isolated:
            self.env.update(REVIEWER_PORT='8093', REVIEWER_STORE=str(self.isolated_root / 'sessions'),
                            REVIEWER_MODEL_URL='http://127.0.0.1:8081', LLAMA_SERVER_URL='http://127.0.0.1:8081',
                            LLAMA_SERVER_MODE='external', QWEN_VISION_RECORD='off')
        self.preferences = {} if isolated else read_json(self.run / 'reviewer-control.json', {})
        self.url = self.preferences.get('model_url') or self.env.get('REVIEWER_MODEL_URL') or self.env.get('LLAMA_SERVER_URL') or 'http://127.0.0.1:8081'
        self.url = self.url.rstrip('/')
        parsed = urllib.parse.urlparse(self.url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ('', '/'):
            raise ControlError('Enter an HTTP(S) model-server address without credentials or a path.')
        self.python = self.root / '.venv/bin/python'

    def record_path(self, kind):
        return self.run / ('control-' + kind + '.json')

    def record(self, kind):
        return read_json(self.record_path(kind), None)

    def app(self, dev=False):
        if self.isolated and dev:
            raise ControlError('The isolated profile cannot control normal or development instances.')
        prefix = 'REVIEWER_DEV_' if dev else 'REVIEWER_'
        port = int(self.env.get(prefix + 'PORT', 8092 if dev else 8091))
        store = self.env.get(prefix + 'STORE')
        return {'kind': 'isolated' if self.isolated else ('dev' if dev else 'normal'), 'port': port, 'store': store,
                'url': f'http://127.0.0.1:{port}'}

    @contextlib.contextmanager
    def transaction(self):
        self.run.mkdir(parents=True, exist_ok=True)
        with (self.run / 'reviewer-control.lock').open('a+') as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ControlError('Another launcher operation is in progress.')
            yield

    def peers_idle(self, changing_model=True, dev=None, caller_pid=None):
        for which in (False, True):
            if dev is not None and dev != which:
                continue
            app = self.app(which)
            if not port_open('127.0.0.1', app['port']):
                continue
            status = get_json(app['url'] + '/api/launcher/status')
            if not status or status.get('checkout') != str(self.root) or not status.get('shared_model_coordination'):
                raise ControlError(f"Application port {app['port']} cannot confirm coordinated use. Leave it running; an authorised application restart is needed before model changes.")
            if status.get('busy') or (status.get('switching') and str(status.get('pid')) != str(caller_pid)):
                raise ControlError(f"The {'development' if which else 'normal'} application is using the model. Finish or cancel its work first.")
            if changing_model and status.get('model_url', '').rstrip('/') != self.url:
                raise ControlError('A running application uses a different model URL; shared-server coordination is unconfirmed.')

    def status(self):
        out = {'model_url': self.url, 'applications': [], 'model': {}}
        for dev in ((False,) if self.isolated else (False, True)):
            app = self.app(dev)
            record = self.record(app['kind'])
            alive = port_open('127.0.0.1', app['port'])
            detail = get_json(app['url'] + '/api/launcher/status') if alive else None
            out['applications'].append(dict(instance=app['kind'], address=app['url'], running=alive,
                owned=owns(record, self.root), confirmed=bool(detail and detail.get('checkout') == str(self.root)),
                busy=detail.get('busy') if detail else None))
        props = get_json(self.url + '/props')
        out['model'] = dict(state='loaded and available' if props and get_json(self.url + '/health') is not None else ('loading or unavailable' if port_open(urllib.parse.urlparse(self.url).hostname, urllib.parse.urlparse(self.url).port or 80) else 'not running'),
            owned=owns(self.record('model'), self.root), model=(props or {}).get('model_path'),
            context=((props or {}).get('default_generation_settings') or {}).get('n_ctx'),
            vision=((props or {}).get('modalities') or {}).get('vision', 'unconfirmed'))
        return out

    def models(self):
        dirs = [str(self.root.parent / 'models')]
        dirs.extend(self.env.get('LLAMA_MODEL_DIRS', '').split(os.pathsep))
        dirs.extend(self.preferences.get('model_directories', []))
        spec = os.pathsep.join(dict.fromkeys(d for d in dirs if d))
        hub = Path(self.env.get('HF_HUB_CACHE') or (str(Path(self.env['HF_HOME']) / 'hub') if self.env.get('HF_HOME') else str(Path.home() / '.cache/huggingface/hub')))
        if self.env.get('QWEN_DISCOVER_HF_CACHE', '1').lower() in ('0', 'false', 'off', 'no'):
            hub = None
        return catalogue.scan_models(spec, hub)

    def add_directory(self, path):
        if self.isolated: raise ControlError('Model configuration changes are disabled in isolated mode.')
        path = str(Path(path).expanduser().resolve())
        if not Path(path).is_dir():
            raise ControlError('Choose an existing model directory.')
        self.preferences['model_directories'] = list(dict.fromkeys(self.preferences.get('model_directories', []) + [path]))
        write_json(self.run / 'reviewer-control.json', self.preferences)

    def connect(self, url):
        if self.isolated: raise ControlError('Isolated mode only connects to the existing external server on 8081.')
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ('', '/'):
            raise ControlError('Enter an HTTP(S) model-server address without credentials or a path.')
        if owns(self.record('model'), self.root):
            raise ControlError('Unload the owned model before changing its connection address.')
        if any(x['running'] for x in self.status()['applications']):
            raise ControlError('Stop owned applications before changing the model connection; external applications are left alone.')
        self.preferences['model_url'] = url.rstrip('/')
        write_json(self.run / 'reviewer-control.json', self.preferences)

    def spawn(self, kind, command, env):
        logs = self.root / 'logs'; logs.mkdir(exist_ok=True)
        log = logs / ('control-' + kind + '.log')
        with log.open('ab') as output:
            proc = subprocess.Popen(command, cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                                    stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        identity = None
        for _ in range(30):
            identity = process_identity(proc.pid)
            if identity and all(str(arg) in identity['command'] for arg in command[1:3]): break
            if proc.poll() is not None: break
            time.sleep(.05)
        if not identity or not all(str(arg) in identity['command'] for arg in command[1:3]):
            raise ControlError(f'Startup identity could not be confirmed; inspect {log.name}.')
        record = dict(root=str(self.root), identity=identity, log=str(log))
        write_json(self.record_path(kind), record)
        return record

    ISOLATED_PORT = 8093

    def _serves(self, record):
        """Owned by this checkout, identity unchanged, and serving this controller's model port."""
        if not owns(record, self.root):
            return False
        port = urllib.parse.urlparse(self.url).port or 80
        return f'--port {port}' in str((record.get('identity') or {}).get('command', ''))

    def server_owner(self):
        """'controller', 'service' (guard-recorded qwen_service.sh server) or None; never inferred from a port."""
        if self.isolated:
            return None
        if self._serves(self.record('model')):
            return 'controller'
        try:
            pid = int((self.shared_run / 'llama-server.pid').read_text().strip())
        except (OSError, ValueError):
            return None
        record = read_json(self.shared_run / f'guard-process-{pid}.json', None)
        if record and record.get('kind') == 'llama-server' and self._serves(record):
            return 'service'
        return None

    def management_facts(self, requester=None):
        parsed = urllib.parse.urlparse(self.url)
        props = get_json(self.url + '/props')
        healthy = bool(props) and get_json(self.url + '/health') is not None
        reachable = props is not None or port_open(parsed.hostname, parsed.port or 80)
        ports = {'normal': self.app(False)['port'] if not self.isolated else None,
                 'dev': self.app(True)['port'] if not self.isolated else None,
                 'isolated': self.ISOLATED_PORT}
        if self.isolated:
            normal_port = int(self.env.get('REVIEWER_NORMAL_PORT', 8091))
            ports.update(normal=normal_port, dev=int(self.env.get('REVIEWER_DEV_PORT', 8092)))
        connected = {name: bool(port) and port_open('127.0.0.1', port) for name, port in ports.items()}
        detail = None
        if requester in ports and connected.get(requester):
            detail = get_json(f'http://127.0.0.1:{ports[requester]}/api/launcher/status')
        return {'url': self.url, 'local': parsed.hostname in ('127.0.0.1', 'localhost'),
                'reachable': reachable, 'healthy': healthy, 'model_path': (props or {}).get('model_path'),
                'owner': self.server_owner(), 'connected': connected, 'checkout': str(self.root),
                'requester_detail': detail}

    def model_management(self, requester=None, requester_detail=None, caller_pid=None):
        facts = self.management_facts(requester if requester_detail is None else None)
        detail = requester_detail if requester_detail is not None else facts.get('requester_detail')
        return decide_model_management(facts, self.isolated, requester, detail, caller_pid)

    def discovered_model(self, selected):
        models = self.models()['models']
        model = next((m for m in models if _same_file(m['model'], selected)), None)
        if not model:
            raise ControlError('Selected model is not a complete discovered appraisal-model candidate.')
        if model.get('projector_candidates', 0) > 1:
            raise ControlError('Several vision projectors were found. Resolve the model/projector pairing before loading.')
        return model

    def profiles_path(self):
        return self.shared_run / PROFILE_FILE

    def launch_profile(self, model_path):
        """The saved launch profile for exactly this model file, validated; None when there is none."""
        saved = read_json(self.profiles_path(), {}) or {}
        for profile in saved.get('profiles', []):
            if _same_file(profile.get('model'), model_path):
                problems = validate_profile(profile)
                if problems:
                    raise ControlError('The saved launch profile for this model cannot be used: '
                                       + '; '.join(problems) + '. Nothing was started.')
                return profile
        return None

    def server_executable(self):
        """An explicitly configured llama-server; never one found on PATH."""
        executable = self.env.get('LLAMA_SERVER_BIN', '')
        if not _executable(executable):
            raise ControlError('No llama-server executable is configured for models without a launch profile. '
                               'Set LLAMA_SERVER_BIN to the absolute path of a compatible build; the launcher '
                               'does not choose one from PATH. Nothing was started.')
        return executable

    def launch_command(self, model):
        """The exact command a model would be started with, without starting it."""
        parsed = urllib.parse.urlparse(self.url)
        profile = self.launch_profile(model['model'])
        if profile:
            return profile_command(profile, parsed.hostname, parsed.port or 80), 'profile'
        command = [self.server_executable(), '--model', model['model'], '--host', parsed.hostname,
                   '--port', str(parsed.port or 80), '--ctx-size', self.env.get('LLAMA_SERVER_CTX', '32768'),
                   '--n-gpu-layers', self.env.get('LLAMA_SERVER_NGL', '99'), '--jinja']
        # No global Qwen-only template, thinking, image-token or extra flags.
        if Path(model['model']).name.startswith('Qwen3.8-Flash-Next-'):
            command += ['--lazy-mode', 'auto']
        if model.get('projector') and self.env.get('QWEN_LOAD_MMPROJ', '1') != '0':
            command += ['--mmproj', model['projector']]
        return command, 'generic'

    def capture_profile(self):
        """Read the running model server's command into a launch profile. Read-only: nothing is adopted or signalled."""
        parsed = urllib.parse.urlparse(self.url)
        port = parsed.port or 80
        found = subprocess.run(['lsof', '-nP', f'-tiTCP:{port}', '-sTCP:LISTEN'], capture_output=True, text=True)
        pids = [p for p in found.stdout.split() if p.strip()]
        if len(pids) != 1:
            raise ControlError(f'Expected one process listening on port {port}; found {len(pids)}.')
        identity = process_identity(pids[0])
        if not identity:
            raise ControlError('The listening process could not be identified.')
        profile, host, live_port, args = parse_server_command(identity['command'])
        problems = validate_profile(profile)
        if str(live_port) != str(port) or host != parsed.hostname:
            problems.append('the running command does not serve this controller address')
        rebuilt = profile_command(profile, host, live_port) if not problems else []
        profile['source'] = {'pid': identity['pid'], 'started': identity.get('lstart'), 'command': identity['command']}
        return {'profile': profile, 'problems': problems, 'rebuilt_command': rebuilt,
                'reproduces_exactly': rebuilt == args,
                'ownership': 'unchanged: capturing a profile does not adopt or control the running process'}

    def save_profile(self, profile):
        if self.isolated:
            raise ControlError('Launch profiles cannot be changed in isolated mode.')
        clean = {k: profile[k] for k in ('binary', 'model', 'projector', 'ctx_size', 'n_gpu_layers', 'extra_args')}
        if 'source' in profile:
            clean['source'] = profile['source']
        problems = validate_profile(clean)
        if problems:
            raise ControlError('Profile not saved: ' + '; '.join(problems) + '.')
        saved = read_json(self.profiles_path(), {}) or {}
        profiles = [p for p in saved.get('profiles', []) if not _same_file(p.get('model'), clean['model'])]
        write_json(self.profiles_path(), {'version': 1, 'profiles': profiles + [clean]})
        return clean

    def _launch_owned(self, model):
        """Start llama-server for a validated model and declare success only on matching reported identity."""
        command, _ = self.launch_command(model)
        record = self.spawn('model', command, self.env)
        until = time.monotonic() + int(self.env.get('QWEN_STARTUP_TIMEOUT', '600'))
        while time.monotonic() < until:
            loaded = get_json(self.url + '/props')
            if loaded and get_json(self.url + '/health') is not None:
                if str(Path(loaded.get('model_path', '')).resolve()) != str(Path(model['model']).resolve()):
                    raise ControlError('Server loaded identity does not match the selection; no review was started.')
                return
            if not owns(record, self.root):
                raise ControlError('Model could not load. Check logs/control-model.log for architecture, memory or projector errors; no review was started.')
            time.sleep(.5)
        raise ControlError('Model is still loading or unavailable. Check model status and logs/control-model.log; it has not been declared ready.')

    def observed_model_state(self):
        """What the model server reports now, for failure messages; nothing is assumed."""
        props = get_json(self.url + '/props')
        if props and get_json(self.url + '/health') is not None:
            return 'A model server is answering and reports ' + (Path(props.get('model_path') or '').name or 'no model identity') + '.'
        parsed = urllib.parse.urlparse(self.url)
        if port_open(parsed.hostname, parsed.port or 80):
            return 'Something is listening on the model port but does not report a ready model.'
        return 'No model server is answering now, so no model is available until one is loaded.'

    def switch_model(self, selected, requester=None, caller_pid=None):
        """Replace the model in a model server this controller verifiably owns."""
        if self.isolated:
            raise ControlError(MSG_ISOLATED)
        if not selected:
            raise ControlError('Select the model to switch to.')
        with Lease(self.url, exclusive=True, directory=self.shared_run):
            permission = self.model_management(requester=requester, caller_pid=caller_pid)
            if not permission['allowed']:
                raise ControlError(permission['reason'])
            if permission['executor'] != 'controller':
                raise ControlError(MSG_SERVICE)
            model = self.discovered_model(selected)
            current = (get_json(self.url + '/props') or {}).get('model_path')
            if _same_file(current, model['model']):
                return {'model': model['model'], 'changed': False}
            self.peers_idle(caller_pid=caller_pid)
            self.launch_command(model)  # a missing executable or bad profile refuses before anything stops
            record = self.record('model')
            if not self._serves(record):
                raise ControlError('Ownership of the model server could not be confirmed again; it was left alone.')
            terminate_owned(record, self.root)
            parsed = urllib.parse.urlparse(self.url)
            until = time.monotonic() + 15
            while port_open(parsed.hostname, parsed.port or 80):
                if time.monotonic() > until:
                    raise ControlError('The previous model server stopped, but its port is still in use; nothing new '
                                       'was started. ' + self.observed_model_state())
                time.sleep(.2)
            try:
                self._launch_owned(model)
            except ControlError as exc:
                raise ControlError(f'{exc} The previous model was stopped before loading began. '
                                   + self.observed_model_state())
            return {'model': model['model'], 'changed': True}

    def switch_model_via_reviewer(self, selected):
        """
        Switch while the normal reviewer runs, through that reviewer's own
        Switch Model Server mechanism (the browser's), so the reviewer
        reconnects to the new model. The reviewer applies the shared
        permission decision as the requester. Returns only after the reviewer
        reports the switch loaded and the server reports the selected model.
        """
        if self.isolated:
            raise ControlError(MSG_ISOLATED)
        if not selected:
            raise ControlError('Select the model to switch to.')
        app = self.app(False)
        detail = get_json(app['url'] + '/api/launcher/status')
        if not detail or detail.get('checkout') != str(self.root):
            raise ControlError('The running reviewer could not confirm it belongs to this checkout; nothing was switched.')
        body = json.dumps({'model': selected}).encode()
        request = urllib.request.Request(app['url'] + '/api/server/restart', data=body, method='POST',
                                         headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                reply = json.load(response)
        except urllib.error.HTTPError as exc:
            try:
                reason = json.load(exc).get('error')
            except (ValueError, OSError):
                reason = None
            raise ControlError(reason or f'The reviewer refused the switch (HTTP {exc.code}).')
        except (OSError, ValueError) as exc:
            raise ControlError(f'The reviewer could not be asked to switch: {exc}')
        if reply.get('method') != 'in-place':
            raise ControlError('The reviewer did not start an in-place model switch; nothing is reported as switched.')
        wanted = Path(selected).name
        until = time.monotonic() + int(self.env.get('QWEN_STARTUP_TIMEOUT', '600')) + 60
        while time.monotonic() < until:
            status = get_json(app['url'] + '/api/server/status') or {}
            switch = status.get('switch') or {}
            if switch.get('state') == 'failed':
                raise ControlError('The switch failed: ' + str(switch.get('error') or 'reason not reported'))
            if switch.get('state') == 'loaded':
                props = get_json(self.url + '/props') or {}
                if Path(str(props.get('model_path') or '')).name != wanted or get_json(self.url + '/health') is None:
                    raise ControlError('The reviewer reported the switch finished, but the model server does not '
                                       'report the selected model ready.')
                return {'model': selected, 'changed': True, 'via': 'reviewer'}
            time.sleep(1)
        raise ControlError('The switch has not finished within the start-up allowance; it has not been declared successful.')

    def start_model(self, selected):
        props = get_json(self.url + '/props')
        if self.isolated:
            if selected or not props or get_json(self.url + '/health') is None:
                raise ControlError('Isolated mode needs the existing external server ready on 8081; model loading and switching are disabled.')
            return
        if props:
            if not selected or str(Path(props.get('model_path', '')).resolve()) == str(Path(selected).resolve()):
                if get_json(self.url + '/health') is None:
                    raise ControlError('The model server is not ready yet. Wait for loading to finish; no application was started.')
                return  # Reuse only explicitly matching identity (or user chose connection only).
            if not owns(self.record('model'), self.root):
                raise ControlError('A different externally managed model is running. It was left alone; select its loaded model or change it where it was started.')
        elif not selected:
            raise ControlError('Select a local model, or connect to an already running model server.')
        parsed = urllib.parse.urlparse(self.url)
        if parsed.hostname not in ('127.0.0.1', 'localhost'):
            raise ControlError('An external remote server must already be available; it is never started or stopped here.')
        model = self.discovered_model(selected)
        self.launch_command(model)  # refuse before anything stops if no executable or profile is usable
        with Lease(self.url, exclusive=True, directory=self.shared_run):
            self.peers_idle()
            if any(x['running'] for x in self.status()['applications']):
                raise ControlError('Stop both application instances before loading a different model, so their connections cannot become stale. No process was stopped.')
            if props:
                terminate_owned(self.record('model'), self.root)
            if port_open(parsed.hostname, parsed.port or 80):
                raise ControlError('The model port is occupied. No port occupant was stopped.')
            self._launch_owned(model)

    def preflight_app(self, dev=False):
        app = self.app(dev)
        if self.isolated: Path(app['store']).mkdir(parents=True, exist_ok=True)
        if not app['store'] or not Path(app['store']).expanduser().is_dir():
            raise ControlError('An existing review store must be configured for this instance.')
        check = subprocess.run([str(self.python), '-B', str(self.root / 'scripts/check_install.py'), '--quiet'], env=self.env, capture_output=True)
        if check.returncode:
            raise ControlError('Application dependencies are unavailable; run the installation checker for details.')

    def start_app(self, dev=False, selected=None):
        app = self.app(dev)
        if port_open('127.0.0.1', app['port']):
            detail = get_json(app['url'] + '/api/launcher/status')
            if detail and detail.get('checkout') == str(self.root):
                if selected:
                    raise ControlError('Application already runs. Select/load a model separately before starting another review.')
                return app['url']
            raise ControlError('Application port is occupied by an unconfirmed process; it was left alone.')
        if self.isolated: Path(app['store']).mkdir(parents=True, exist_ok=True)
        if not app['store'] or not Path(app['store']).expanduser().is_dir():
            raise ControlError('This instance needs an existing REVIEWER_STORE or REVIEWER_DEV_STORE; no substitute store was created.')
        check = subprocess.run([str(self.python), '-B', str(self.root / 'scripts/check_install.py'), '--quiet'], env=self.env, capture_output=True)
        if check.returncode:
            raise ControlError('Application dependencies are unavailable; run the installation checker for details.')
        self.start_model(selected)
        props = get_json(self.url + '/props') or {}
        env = dict(self.env, AMR_LAUNCHER_INSTANCE=app['kind'], LLAMA_SERVER_MODE='external', LLAMA_SERVER_URL=self.url, REVIEWER_MODEL_URL=self.url,
                   QWEN_LLM_BACKEND='llama-server', QWEN_APP_PORT=str(app['port']), QWEN_REVIEW_STORE=str(Path(app['store']).expanduser()),
                   QWEN_SHARED_LOCK_DIR=str(self.shared_run), QWEN_SERVICE_MANAGED='0', PYTHONDONTWRITEBYTECODE='1')
        record = self.spawn(app['kind'], [str(self.python), '-B', str(self.root / 'app/server.py'), '--backend', 'llama-server',
                    '--llama-url', self.url, '--model', props['model_path'], '--host', '127.0.0.1', '--port', str(app['port'])], env)
        until = time.monotonic() + 90
        while time.monotonic() < until:
            detail = get_json(app['url'] + '/api/launcher/status')
            if detail and detail.get('checkout') == str(self.root): return app['url']
            if not owns(record, self.root): raise ControlError('Application exited; check its control log.')
            time.sleep(.25)
        raise ControlError('Application did not become ready within 90 seconds; check status/logs. It has not been declared ready.')

    def stop_app(self, dev=False):
        app = self.app(dev); record = self.record(app['kind'])
        if not owns(record, self.root):
            if port_open('127.0.0.1', app['port']): raise ControlError('Application was not started by this controller; it was left alone.')
            return
        # The exclusive lease proves that no coordinated model work is active,
        # even if this owned application's HTTP endpoint is hung or not ready.
        with Lease(self.url, exclusive=True, directory=self.shared_run):
            terminate_owned(record, self.root, timeout=20, escalate=False, label='reviewer application')

    def unload(self):
        """Stop AI Model: the launcher-owned model server only, with no reviewer connected."""
        if self.isolated: raise ControlError('Model unload is disabled in isolated mode.')
        record = self.record('model')
        if not self._serves(record):
            raise ControlError('No model server started by this launcher is running. Model servers started '
                               'elsewhere are never stopped here.')
        connected = [INSTANCE_LABELS[k] for k, v in self.management_facts()['connected'].items() if v]
        if connected:
            raise ControlError('The ' + ' and '.join(connected) + ' reviewer application is still connected to '
                               'the model server. Stop it first, or use Stop All. Nothing was stopped.')
        with Lease(self.url, exclusive=True, directory=self.shared_run):
            self.peers_idle()
            terminate_owned(record, self.root, timeout=30, escalate=False, label='model server')

    def stop_all(self):
        """End a session: the launcher's reviewer first, then the launcher-owned model server."""
        if self.isolated:
            raise ControlError('The isolated test instance stops only its reviewer; the model server is never stopped from it.')
        steps = []
        app = self.app(False)
        if port_open('127.0.0.1', app['port']):
            if not owns(self.record(app['kind']), self.root):
                raise ControlError(f"The reviewer on port {app['port']} was not started by this launcher; "
                                   'nothing was stopped.')
            self.stop_app(False)
            steps.append('The reviewer has stopped.')
        else:
            steps.append('The reviewer was not running.')
        if self._serves(self.record('model')):
            connected = [INSTANCE_LABELS[k] for k, v in self.management_facts()['connected'].items() if v]
            if connected:
                steps.append('The AI model is still running because the ' + ' and '.join(connected)
                             + ' reviewer application is connected to it.')
            else:
                self.unload()
                steps.append('The AI model server has stopped and released its memory.')
        else:
            parsed = urllib.parse.urlparse(self.url)
            steps.append('The AI model server is managed outside this launcher and was left running.'
                         if port_open(parsed.hostname, parsed.port or 80) else 'No AI model server was running.')
        return {'message': ' '.join(steps)}


# Presentation data for the native control window. Derived from file names
# and the controller's own status only; nothing here starts, stops or probes
# beyond what status() already reads, and no model list is hard-coded.
_QUANT = re.compile(r'(?:^|[-_.])((?:UD-)?(?:I?Q\d[A-Za-z0-9_]*|BF16|F16|F32|MXFP4[A-Za-z0-9_]*))$', re.I)
_NAME_NOISE = {'gguf', 'it', 'instruct', 'chat'}


def readable_model_name(path):
    """('Qwen3.8 Flash Next', 'Q6_K') from a GGUF path; the file name stays the authority."""
    if not path:
        return '', ''
    stem = catalogue.display_stem(Path(str(path)).name)
    quant = ''
    match = _QUANT.search(stem)
    if match:
        quant = match.group(1)
        stem = stem[:match.start()]
    words = [w for w in re.split(r'[-_ ]+', stem) if w and w.lower() not in _NAME_NOISE]
    if not words:
        return catalogue.display_stem(Path(str(path)).name), quant
    words[0] = words[0][:1].upper() + words[0][1:]
    return ' '.join(words), quant


def _same_file(a, b):
    try:
        return bool(a and b) and str(Path(a).resolve()) == str(Path(b).resolve())
    except (OSError, ValueError):
        return False


def launcher_summary(controller, result):
    """Window-ready fields added beside status(); the controller remains authoritative for actions."""
    model = result['model']
    name, quant = readable_model_name(model.get('model'))
    loaded = model.get('state') == 'loaded and available'
    # Management comes from the same decision the browser uses, so the two
    # can never describe ownership differently.
    permission = controller.model_management()
    route = 'launcher' if permission['allowed'] else None
    if not permission['allowed'] and not controller.isolated and result['applications'][0]['running']:
        # The running normal reviewer can switch in place (the browser's
        # mechanism); the launcher asks it to, so both interfaces share one workflow.
        as_reviewer = controller.model_management(requester='normal')
        if as_reviewer['allowed'] and as_reviewer['executor'] == 'controller':
            permission, route = as_reviewer, 'reviewer'
        elif as_reviewer['reason'] and permission['management'] in ('owned', 'service'):
            permission = as_reviewer
    management = permission['management']
    app = result['applications'][0]
    if app['running'] and (app['confirmed'] or app['owned']):
        app_state = 'running'
    elif app['running']:
        app_state = 'port occupied'
    else:
        app_state = 'stopped'
    vision = model.get('vision')
    vision_state = 'available' if vision is True else ('unavailable' if vision is False else 'unconfirmed')
    local = urllib.parse.urlparse(controller.url).hostname in ('127.0.0.1', 'localhost')
    running = any(a['running'] for a in result['applications'])
    # Loading a model when the reviewer starts is a start, not a switch: only
    # when no model server is reachable at all and nothing is connected.
    load_on_start = (not controller.isolated and local and management == 'none' and not running)
    return {
        'profile': 'isolated' if controller.isolated else 'normal',
        'application': {'state': app_state, 'owned': app['owned'], 'busy': app.get('busy'),
                        'address': app['address'], 'store': controller.app().get('store') or '',
                        'can_stop': bool(app['owned'] and app['running']),
                        'stop_note': '' if app['owned'] or not app['running'] else
                        'This reviewer was not started by this launcher; it will be left alone.'},
        'model': {'name': name, 'quantisation': quant, 'file': Path(model['model']).name if model.get('model') else '',
                  'loaded': loaded, 'state': model.get('state'), 'management': management, 'vision': vision_state},
        'switching': {'allowed': permission['allowed'], 'reason': permission['reason'],
                      'management': permission['management'], 'route': route},
        'load_on_start': load_on_start,
        'model_stop': _model_stop(controller, management, result),
        'stop_all': _stop_all(controller, management, app),
        'restart': {'allowed': bool(app['owned'] and app['running']),
                    'note': 'Restarts the reviewer application only; the model server is not changed.'},
    }


def _model_stop(controller, management, result):
    reason = ''
    if controller.isolated:
        reason = 'The test instance never stops the model server.'
    elif management == 'external':
        reason = 'The model server is managed outside this launcher; it is never stopped here.'
    elif management == 'service':
        reason = 'The model server was started by the service script; stop it with that script.'
    elif management == 'none':
        reason = 'No AI model server is running.'
    elif any(a['running'] for a in result['applications']):
        reason = 'A reviewer is still connected. Stop it first, or use Stop All.'
    return {'allowed': not reason, 'reason': reason}


def _stop_all(controller, management, app):
    if controller.isolated:
        return {'allowed': False, 'reason': 'The test instance has no Stop All; use Stop Reviewer.'}
    if app['running'] and not app['owned']:
        return {'allowed': False, 'reason': 'The reviewer was not started by this launcher; it is left alone.'}
    if (app['running'] and app['owned']) or management == 'owned':
        return {'allowed': True, 'reason': ''}
    return {'allowed': False, 'reason': 'Nothing started by this launcher is running.'}


def launcher_models(result, loaded_path=None):
    """Annotate catalogue entries for display; exclusions stay non-selectable with their reason."""
    for item in result.get('models', []):
        name, quant = readable_model_name(item['model'])
        item.update(display_name=name, quantisation=quant, selectable=True,
                    loaded=_same_file(item['model'], loaded_path))
    for item in result.get('excluded', []):
        name, quant = readable_model_name(item.get('path'))
        item.update(display_name=name or item.get('label', ''), quantisation=quant, selectable=False)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['status', 'models', 'start', 'stop', 'restart', 'open', 'load', 'unload', 'add-directory', 'connect', 'switch-model', 'permission', 'model-profile', 'stop-all'])
    parser.add_argument('--capture', action='store_true', help='model-profile: read the running server command (read-only)')
    parser.add_argument('--save', action='store_true', help='model-profile --capture: also save it as the launch profile')
    parser.add_argument('--show-command', action='store_true', help='model-profile: print the command --model would start with (nothing is started)')
    parser.add_argument('--requester', choices=['normal', 'dev', 'isolated'], help='Reviewer application asking to switch (browser); omitted for the launcher')
    parser.add_argument('--caller-pid')
    parser.add_argument('--dev', action='store_true'); parser.add_argument('--model'); parser.add_argument('--path'); parser.add_argument('--url')
    parser.add_argument('--plain', action='store_true')
    parser.add_argument('--isolated', action='store_true', help='App 8093, separate private store/ownership records; existing external model only')
    args = parser.parse_args()
    try:
        c = Controller(isolated=args.isolated)
        # status and models only read; they do not take the operation lock, so
        # the control window can still report state while an action runs.
        read_only = args.command in ('status', 'models', 'permission') or (args.command == 'model-profile' and not args.save)
        via_reviewer = (args.command == 'switch-model' and args.requester is None and not args.isolated
                        and port_open('127.0.0.1', c.app(False)['port']))
        read_only = read_only or via_reviewer
        lock = contextlib.nullcontext() if read_only else c.transaction()
        with lock:
            result = None
            if args.command == 'status':
                result = c.status()
                if not args.plain: result['launcher'] = launcher_summary(c, result)
            elif args.command == 'model-profile':
                if args.show_command:
                    command, source = c.launch_command(c.discovered_model(args.model or ''))
                    result = {'command': command, 'source': source, 'started': False}
                elif args.capture:
                    result = c.capture_profile()
                    if args.save:
                        if result['problems'] or not result['reproduces_exactly']:
                            raise ControlError('Captured profile not saved: ' + ('; '.join(result['problems']) or 'it does not reproduce the running command exactly') + '.')
                        result['saved'] = c.save_profile(result['profile'])
                else:
                    result = read_json(c.profiles_path(), {}) or {'profiles': []}
            elif args.command == 'permission':
                result = c.model_management(args.requester, caller_pid=args.caller_pid)
            elif args.command == 'models':
                result = c.models()
                if not args.plain: launcher_models(result, (get_json(c.url + '/props') or {}).get('model_path'))
            elif args.command == 'add-directory': c.add_directory(args.path or '')
            elif args.command == 'connect': c.connect(args.url or '')
            elif args.command == 'load': c.start_model(args.model)
            elif args.command == 'switch-model':
                result = (c.switch_model_via_reviewer(args.model) if via_reviewer
                          else c.switch_model(args.model, args.requester, args.caller_pid))
            elif args.command == 'start': result = {'address': c.start_app(args.dev, args.model)}
            elif args.command == 'stop': c.stop_app(args.dev)
            elif args.command == 'restart':
                c.preflight_app(args.dev)
                c.start_model(args.model)
                c.stop_app(args.dev); result = {'address': c.start_app(args.dev, args.model)}
            elif args.command == 'unload': c.unload()
            elif args.command == 'stop-all': result = c.stop_all()
            elif args.command == 'open':
                app = c.app(args.dev)
                detail = get_json(app['url'] + '/api/launcher/status')
                if not detail or detail.get('checkout') != str(c.root): raise ControlError('This application is not confirmed ready; start it first.')
                subprocess.run(['open', app['url']], check=True)
            if args.plain and args.command == 'models':
                for model in result['models']:
                    print(model['label'] + f" · {model.get('size_bytes', 0)/1e9:.1f} GB · files complete; compatibility unconfirmed · " + ('projector found, vision unconfirmed' if model.get('projector') else 'text only; projector not found') + '\t' + model['model'])
            elif args.plain and args.command == 'status':
                for app in result['applications']:
                    print(f"{app['instance']}: {('running' if app['confirmed'] or app['owned'] else 'port occupied; identity unconfirmed') if app['running'] else 'stopped'}; {'owned' if app['owned'] else 'external/unconfirmed'}; {app['address']}")
                print('Model: ' + result['model']['state'] + '; ' + ('owned' if result['model']['owned'] else 'external') + '; ' + str(result['model'].get('model') or 'identity not reported'))
            else: print(json.dumps(result or {'ok': True}, indent=2))
    except (ControlError, ModelBusy, OSError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr); return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
