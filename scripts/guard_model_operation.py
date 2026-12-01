#!/usr/bin/env python3
"""Guard legacy service mutations with shared leases and exact process identity."""
import os
from pathlib import Path
import subprocess
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from reviewer_lifecycle import Controller, ControlError, owns, process_identity, read_json, write_json
from shared_model_access import Lease, ModelBusy

ROOT = Path(__file__).resolve().parents[1]


def recorded_pids(root):
    result = {}
    for kind in ('app-server', 'llama-server'):
        path = root / 'run' / (kind + '.pid')
        try:
            pid = int(path.read_text().strip())
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            raise ControlError('Legacy PID record is invalid; no process was stopped.')
        if process_identity(pid): result[kind] = pid
    return result


def verify_pid(pid, root=ROOT):
    record = read_json(root / 'run' / f'guard-process-{pid}.json')
    if not owns(record, root):
        raise ControlError('Legacy process ownership is unconfirmed. It was left alone; use its original control until an authorised handover.')


def main():
    try:
        if sys.argv[1:2] == ['--verify-pid']:
            verify_pid(int(sys.argv[2])); return 0
        controller = Controller()
        port = os.environ.get('LLAMA_SERVER_PORT', '8081')
        if '--llama-port' in sys.argv:
            port = sys.argv[sys.argv.index('--llama-port') + 1]
        controller.url = os.environ.get('LLAMA_SERVER_URL') or f"http://{os.environ.get('LLAMA_SERVER_HOST', '127.0.0.1')}:{port}"
        with Lease(controller.url, exclusive=True):
            controller.peers_idle(caller_pid=os.environ.get('AMR_MODEL_CALLER_PID'))
            before = recorded_pids(ROOT)
            external = os.environ.get('LLAMA_SERVER_MODE') == 'external'
            if external: before.pop('llama-server', None)
            for pid in before.values(): verify_pid(pid)
            result = subprocess.run(sys.argv[1:], env=dict(os.environ, AMR_MODEL_GUARD_HELD='1')).returncode
            # Only newly created, recorded PIDs are attributed to this invocation.
            # Existing unrecorded/external services are never adopted.
            for kind, pid in recorded_pids(ROOT).items():
                if external and kind == 'llama-server': continue
                if pid not in before.values():
                    identity = process_identity(pid)
                    if identity:
                        write_json(ROOT / 'run' / f'guard-process-{pid}.json', {'root':str(ROOT),'identity':identity,'kind':kind})
            return result
    except (ControlError, ModelBusy, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
