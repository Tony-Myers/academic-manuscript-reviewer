"""Cross-process leases for the shared local model; no inference or process control."""
import hashlib
import os
from pathlib import Path
import fcntl

ROOT = Path(__file__).resolve().parents[1]


class ModelBusy(RuntimeError):
    pass


class Lease:
    def __init__(self, url=None, exclusive=False, directory=None):
        url = (url or os.environ.get('LLAMA_SERVER_URL', 'http://127.0.0.1:8081')).rstrip('/')
        # localhost and loopback name the same shared service.
        url = url.replace('://localhost:', '://127.0.0.1:')
        base = Path(directory or os.environ.get('QWEN_SHARED_LOCK_DIR', ROOT / 'run'))
        base.mkdir(parents=True, exist_ok=True)
        self.file = (base / ('model-use-' + hashlib.sha256(url.encode()).hexdigest()[:16] + '.lock')).open('a+')
        try:
            fcntl.flock(self.file, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            self.file.close()
            raise ModelBusy('The shared model is in use or being changed. Finish or cancel active work first.')

    def close(self):
        if not self.file.closed:
            fcntl.flock(self.file, fcntl.LOCK_UN)
            self.file.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
