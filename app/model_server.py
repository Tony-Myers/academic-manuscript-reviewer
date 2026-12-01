"""
model_server.py -- connection status, model switching and model discovery.

The browser needs to know four separate things about the model server, and
used to be told only one of them (whether the app answered at all):

  who manages it     managed (a launcher here started llama-server and may
                     stop it to change model), external (somebody else started
                     it; the app only connects), or in-process (MLX)
  connection         connected, loading, or unreachable
  which model        the model the server reports, not the one requested
  switch progress    loading, loaded, or failed, with the reason

Nothing here starts or stops a process directly. A switch runs
scripts/qwen_service.sh switch-model, which stops only a llama-server whose
pid it recorded itself. Kept apart from server.py so it can be tested without
a model, a server, or a network.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

import llm_backend

MODE_MANAGED = llm_backend.LLAMA_MODE_MANAGED
MODE_EXTERNAL = llm_backend.LLAMA_MODE_EXTERNAL
MODE_IN_PROCESS = "in-process"

EXTERNAL_RESTART_REASON = (
    "llama-server is managed outside this app (external mode). Restart it "
    "yourself with the model you want; this page detects the change."
)
FULL_RESTART_REASON = (
    "Changing between an MLX model and a llama.cpp model restarts the app, "
    "which is only possible when it was started with scripts/qwen_service.sh."
)


def service_managed() -> bool:
    """True when scripts/qwen_service.sh started this app and may restart it."""
    return os.environ.get("QWEN_SERVICE_MANAGED", "").strip() == "1"


def connection_mode(model_name: str) -> str:
    """managed, external or in-process, for the model this app is using."""
    try:
        backend = llm_backend.resolve_backend(model_name)
    except llm_backend.BackendError:
        return MODE_EXTERNAL
    if backend != llm_backend.BACKEND_LLAMA_SERVER:
        return MODE_IN_PROCESS
    # With no launcher to say otherwise, the app owns nothing it could restart.
    return llm_backend.llama_server_mode() or MODE_EXTERNAL


def server_url() -> str:
    return (os.environ.get("LLAMA_SERVER_URL")
            or llm_backend.DEFAULT_LLAMA_SERVER_URL).rstrip("/")


def restart_availability(mode: str) -> Dict[str, Any]:
    """Whether the browser may offer Restart, and why not when it may not."""
    if mode == MODE_EXTERNAL:
        return {"available": False, "reason": EXTERNAL_RESTART_REASON}
    if mode == MODE_MANAGED:
        return {"available": True, "reason": ""}
    if service_managed():
        return {"available": True, "reason": ""}
    return {"available": False, "reason": FULL_RESTART_REASON}


# ---------------------------------------------------------------------------
# Switch state
# ---------------------------------------------------------------------------

class SwitchInProgress(RuntimeError):
    """A model-dependent operation was refused because a model is loading."""


class ModelSwitch:
    """
    The state of the most recent in-place model switch, and the
    model-dependent operations in progress, shared by threads.

    The two exclude each other under one lock: a switch cannot begin while an
    appraisal, chat answer or other model call is running, and none of those
    can begin while a model is loading. A switch therefore never interrupts
    work silently; the user finishes or cancels it first.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._operations: Dict[str, int] = {}
        self._state: Dict[str, Any] = {
            "state": "idle", "target": None, "target_name": None,
            "error": None, "detail": [], "started_at": None,
            "finished_at": None, "loaded_model": None, "model_identified": None,
        }

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            state = dict(self._state)
            state["detail"] = list(state["detail"])
            state["active_operations"] = dict(self._operations)
            return state

    def busy(self) -> bool:
        with self._lock:
            return self._state["state"] == "loading"

    def acquire(self, kind: str) -> str:
        """Register one model-dependent operation; refused while loading."""
        with self._lock:
            if self._state["state"] == "loading":
                raise SwitchInProgress(
                    f"A model is loading ({self._state.get('target_name') or 'model'}). "
                    "Try again when the status shows it loaded.")
            self._operations[kind] = self._operations.get(kind, 0) + 1
        return kind

    def release(self, kind: str) -> None:
        with self._lock:
            remaining = self._operations.get(kind, 0) - 1
            if remaining > 0:
                self._operations[kind] = remaining
            else:
                self._operations.pop(kind, None)

    def active_operations(self) -> Dict[str, int]:
        with self._lock:
            return dict(self._operations)

    def begin(self, target: str) -> bool:
        """Mark a switch as started; False if one is already in progress or
        a model-dependent operation is still running."""
        with self._lock:
            if self._state["state"] == "loading" or self._operations:
                return False
            self._state.update(state="loading", target=target,
                               target_name=Path(target).name, error=None,
                               detail=[], started_at=time.time(),
                               finished_at=None, loaded_model=None,
                               model_identified=None)
            return True

    def succeed(self, loaded_model: str) -> None:
        with self._lock:
            self._state.update(state="loaded", finished_at=time.time(),
                               loaded_model=loaded_model or None,
                               model_identified=bool(loaded_model))

    def fail(self, error: str, detail: Optional[List[str]] = None) -> None:
        with self._lock:
            self._state.update(state="failed", finished_at=time.time(),
                               error=error, detail=list(detail or []))


_TIMESTAMP = re.compile(r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\]\s?")
_EXPLANATION_STARTS = ("llama-server does not know", "llama-server rejected")


def _clean_lines(output: str) -> List[str]:
    lines = []
    for raw in (output or "").splitlines():
        line = _TIMESTAMP.sub("", raw).rstrip()
        if line.strip():
            lines.append(line)
    return lines


def summarise_failure(output: str, returncode: int) -> str:
    """A short, accurate account of why the service script failed."""
    lines = _clean_lines(output)
    picked: List[str] = []
    for i, line in enumerate(lines):
        text = line.strip()
        if text.startswith("ERROR:"):
            picked.append(text)
        elif text.startswith(_EXPLANATION_STARTS):
            picked.extend(l.strip() for l in lines[i:i + 5])
            break
    if not picked:
        picked = [l.strip() for l in lines[-3:]] or [
            f"The service script exited with status {returncode} and printed nothing."]
    # De-duplicate while keeping order; keep it readable in a status line.
    seen, unique = set(), []
    for text in picked:
        if text not in seen:
            seen.add(text)
            unique.append(text)
    return " ".join(unique[:8])


def perform_switch(switch: ModelSwitch, target: str, *, command: List[str],
                   cwd: str, reload: Callable[[str], str],
                   timeout: float, run: Optional[Callable[..., Any]] = None,
                   require_identity: bool = False) -> None:
    """
    Run the service's switch-model command, then reconnect and verify.

    With require_identity, a server that does not report which model it
    loaded is a failure rather than an unconfirmed success.

    Success is reported only after the script has seen llama-server answer
    ready AND the app has reconnected AND the server's reported model, when it
    reports one, is the file that was asked for.
    """
    run = run or subprocess.run
    try:
        result = run(command, cwd=cwd, capture_output=True, text=True,
                     timeout=timeout)
    except subprocess.TimeoutExpired:
        switch.fail(f"llama-server did not report ready within {timeout:.0f} "
                    "seconds. See logs/llama-server.log.")
        return
    except OSError as exc:
        switch.fail(f"Could not run the service script: {exc}")
        return

    output = (result.stdout or "") + "\n" + (result.stderr or "")
    if result.returncode != 0:
        switch.fail(summarise_failure(output, result.returncode),
                    detail=_clean_lines(output)[-20:])
        return

    try:
        loaded = reload(target) or ""
    except Exception as exc:                                    # noqa: BLE001
        switch.fail("llama-server reported ready, but the app could not "
                    f"connect to it: {exc}")
        return

    wanted = Path(target).name
    if require_identity and not loaded:
        switch.fail("The model server did not report which model it loaded, so the "
                    "switch is not confirmed. Check the model status before starting a review.")
        return
    if loaded and loaded != wanted:
        switch.fail(f"llama-server reports {loaded} loaded, not {wanted}.")
        return
    switch.succeed(loaded)


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

def build_status(*, mode: str, url: Optional[str], probe: Optional[str],
                 served: str, configured_model: str, switch: Dict[str, Any],
                 restart: Dict[str, Any], in_process_loaded: bool = False) -> Dict[str, Any]:
    """
    One status record for the browser. probe is ready / loading / down for
    llama-server, or None for an in-process backend.
    """
    configured_name = (Path(configured_model).name
                       if configured_model.lower().endswith(".gguf")
                       else configured_model)
    if mode == MODE_IN_PROCESS:
        connection = "in-process"
    else:
        connection = {"ready": "connected", "loading": "loading"}.get(probe or "", "unreachable")

    identified = bool(served)
    if switch.get("state") == "loading":
        model_state = "loading"
        message = f"Loading {switch.get('target_name') or 'the selected model'}..."
    elif switch.get("state") == "failed":
        model_state = "failed"
        message = f"Model failed to load: {switch.get('error') or 'reason not reported'}"
    elif mode == MODE_IN_PROCESS:
        model_state = "loaded" if in_process_loaded else "loading"
        identified = in_process_loaded
        served = configured_name if in_process_loaded else ""
        message = served or "Loading the model in this process..."
    elif connection == "connected":
        model_state = "loaded"
        message = served or ("Connected; llama-server did not report which "
                             "model it has loaded.")
    elif connection == "loading":
        model_state = "loading"
        message = "llama-server is loading a model."
    else:
        model_state = "unknown"
        message = f"llama-server is not reachable at {url}."

    matches = None
    if mode == MODE_MANAGED and served and configured_model.lower().endswith(".gguf"):
        matches = served == configured_name

    return {
        "mode": mode,
        "server_url": url if mode != MODE_IN_PROCESS else None,
        "connection": connection,
        "model_state": model_state,
        "loaded_model": served or None,
        "model_identified": identified,
        "configured_model": configured_name,
        "configured_model_id": configured_model,
        "model_matches_configured": matches,
        "restart_available": bool(restart.get("available")),
        "restart_unavailable_reason": restart.get("reason") or "",
        "switch": switch,
        "message": message,
    }


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------
#
# Models are offered from three places, in this order:
#   built-in aliases (server.MODEL_CHOICES)  handled in server.py
#   LLAMA_MODEL_DIRS                         directories the user names
#   the Hugging Face hub cache               models--*/snapshots/<revision>/
#
# Discovery reads directory entries, file sizes and the first four bytes of
# each model file (the GGUF magic number). It never loads weights, never
# follows directory links, never walks more than _MAX_DEPTH levels below a
# configured directory, and never opens anything outside those directories
# and the hub cache: the home directory is not scanned. Results are cached by
# ModelCatalogue until a refresh is asked for, so the selector does not cause
# a recursive scan on every page load.

_SHARD = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)
_GGUF_MAGIC = b"GGUF"
_MAX_DEPTH = 4          # levels below each LLAMA_MODEL_DIRS entry
_SNAPSHOT_DEPTH = 3     # levels below each hub snapshot
SOURCE_DIRS = "LLAMA_MODEL_DIRS"
SOURCE_HF = "Hugging Face cache"

VISION_UNVERIFIED = "unverified"   # a projector sits beside the model
VISION_UNAVAILABLE = "unavailable" # no projector: llama.cpp cannot take images
VISION_AVAILABLE = "available"     # only ever set from the server's own report


def is_projector(name: str) -> bool:
    """Multimodal projector files are loaded with a model, never as one."""
    return "mmproj" in name.lower()


def shard_numbers(name: str) -> Optional[tuple]:
    """(part, total) for a split GGUF name such as x-00001-of-00003.gguf."""
    match = _SHARD.search(name)
    return (int(match.group(1)), int(match.group(2))) if match else None


def shard_paths(first: Path) -> List[Path]:
    """Every part of a split model, given any part; [first] when not split."""
    first = Path(first)
    match = _SHARD.search(first.name)
    if not match:
        return [first]
    stem, total = first.name[:match.start()], int(match.group(2))
    of = first.name[match.start():match.end()][6:10]          # keeps "-of-" case
    return [first.with_name(f"{stem}-{part:05d}{of}{total:05d}.gguf")
            for part in range(1, total + 1)]


def display_stem(name: str) -> str:
    """File name without the shard suffix and extension."""
    match = _SHARD.search(name)
    if match:
        return name[:match.start()]
    return name[:-5] if name.lower().endswith(".gguf") else name


def gguf_problem(path: Any) -> str:
    """
    Why a GGUF model cannot be offered, or "" when it can. A missing part of a
    split model, a link whose target is missing (an interrupted download), an
    empty file, an unreadable file and a file without the GGUF header are each
    named. At most four bytes of the first part are read.
    """
    path = Path(path)
    parts = shard_paths(path)
    missing = [part for part in parts if not part.is_file()]
    if missing:
        if len(parts) > 1:
            return f"incomplete: {len(missing)} of {len(parts)} parts missing"
        if path.is_symlink():
            return "incomplete download: the cached file is missing"
        return "file not found"
    for part in parts:
        try:
            size = part.stat().st_size
        except OSError as exc:
            return f"not accessible ({type(exc).__name__})"
        if size < len(_GGUF_MAGIC):
            label = "" if len(parts) == 1 else f" ({part.name})"
            return f"incomplete: empty or truncated file{label}"
    try:
        with open(path, "rb") as handle:
            head = handle.read(len(_GGUF_MAGIC))
    except OSError as exc:
        return f"not readable ({type(exc).__name__})"
    if head != _GGUF_MAGIC:
        return "not a GGUF file (header missing)"
    return ""


def _snapshot_root(path: Path) -> Optional[Path]:
    """The hub snapshot folder holding path, when it is in one."""
    for parent in path.parents:
        if parent.parent.name == "snapshots" and parent.parent.parent.name.startswith("models--"):
            return parent
    return None


def find_projector(model: Any) -> Dict[str, Any]:
    """
    The projector to load with a model: a readable *mmproj*.gguf in the
    model's own folder, or -- only inside a Hugging Face snapshot, where every
    file belongs to the same repository -- in a folder above it up to the
    snapshot root (split models are often kept in a subfolder). Nothing is
    assumed from the model's name, and a projector is never evidence that the
    model accepts images; the server confirms that after loading.
    """
    model = Path(model)
    folders = [model.parent]
    root = _snapshot_root(model)
    if root is not None and model.parent != root:
        for parent in model.parent.parents:
            folders.append(parent)
            if parent == root:
                break
    for folder in folders:
        try:
            names = sorted(entry.name for entry in folder.iterdir()
                           if entry.name.lower().endswith(".gguf") and is_projector(entry.name))
        except OSError:
            continue
        usable = [name for name in names if not gguf_problem(folder / name)]
        if usable:
            return {"path": str(folder / usable[0]), "candidates": len(usable),
                    "adjacent": folder == model.parent}
    return {"path": None, "candidates": 0, "adjacent": False}


def model_file_details(path: Any) -> Dict[str, Any]:
    """Parts, size and projector of a GGUF model, from directory entries only."""
    path = Path(path)
    parts = shard_paths(path)
    size = 0
    for part in parts:
        try:
            size += part.stat().st_size
        except OSError:
            pass
    projector = find_projector(path)
    proj = projector["path"]
    if proj:
        detail = (f"Vision projector found: {Path(proj).name}. Whether this model accepts "
                  "images is confirmed by llama-server after it loads.")
        if projector["candidates"] > 1:
            detail += f" {projector['candidates']} projectors were found; the first by name is used."
    else:
        detail = "No vision projector beside this model; it will be loaded for text only."
    return {"parts": len(parts), "size_bytes": size, "projector": proj,
            "projector_name": Path(proj).name if proj else "",
            "vision": VISION_UNVERIFIED if proj else VISION_UNAVAILABLE,
            "vision_detail": detail, "projector_candidates": projector["candidates"],
            "discovery_state": "files complete", "compatibility": "unconfirmed"}


def _walk_gguf(folder: Path, max_depth: int) -> List[Path]:
    """GGUF names below folder, depth-limited, hidden folders and links skipped."""
    found: List[Path] = []
    base = len(folder.parts)

    def ignore(_exc):        # an unreadable folder is skipped, not fatal
        return None

    for dirpath, dirnames, filenames in os.walk(folder, onerror=ignore, followlinks=False):
        depth = len(Path(dirpath).parts) - base
        dirnames[:] = (sorted(d for d in dirnames if not d.startswith("."))
                       if depth < max_depth else [])
        for name in sorted(filenames):
            if name.lower().endswith(".gguf"):
                found.append(Path(dirpath) / name)
    return found


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _hub_files(hub: Path) -> List[tuple]:
    """(path, repo id) for GGUF files in the hub cache, one per file name in a
    repository: the revision refs/main names first, then the newest."""
    try:
        repos = sorted(p for p in hub.iterdir() if p.name.startswith("models--") and p.is_dir())
    except OSError:
        return []
    out: List[tuple] = []
    for repo_dir in repos:
        try:
            revisions = [p for p in (repo_dir / "snapshots").iterdir() if p.is_dir()]
        except OSError:
            continue
        try:
            main = (repo_dir / "refs" / "main").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            main = ""
        chosen: Dict[str, Path] = {}
        for revision in sorted(revisions, key=lambda p: (p.name == main, _mtime(p)), reverse=True):
            for path in _walk_gguf(revision, _SNAPSHOT_DEPTH):
                chosen.setdefault(path.relative_to(revision).as_posix(), path)
        repo = repo_dir.name[len("models--"):].replace("--", "/")
        out.extend((path, repo) for _, path in sorted(chosen.items()))
    return out


def file_identity(path: Any) -> str:
    """One key per file however it is reached (hub links, two configured
    directories naming the same folder, a path with ~)."""
    try:
        return os.path.realpath(os.path.expanduser(str(path)))
    except (OSError, ValueError):
        return str(path)


def _label_models(models: List[Dict[str, Any]]) -> None:
    for item in models:
        label = display_stem(Path(item["model"]).name)
        if item["parts"] > 1:
            label += f" ({item['parts']} parts)"
        item["label"] = label
    counts: Dict[str, int] = {}
    for item in models:
        counts[item["label"]] = counts.get(item["label"], 0) + 1
    for item in models:
        if counts[item["label"]] > 1:
            where = item.get("repo") or Path(item["model"]).parent.name
            item["label"] = f"{item['label']} [{where}]"


def appraisal_model_problem(path):
    """Conservative filename exclusions; a complete GGUF is not proof of chat suitability."""
    name = Path(path).name.lower()
    if re.search(r'(?:^|[-_])(?:bge|e5|gte|embedding|embed|nomic-embed|jina-embeddings)(?:[-_.]|$)', name):
        return 'embedding-only model; unsuitable for manuscript appraisal'
    return ''


def configured_model_directories(root, spec=None):
    """Share launcher folders with the browser; never scan unrelated stores."""
    root = Path(root)
    directories = [str(root.parent / 'models')]
    directories.extend((spec or '').split(os.pathsep))
    try:
        saved = json.loads((root / 'run/reviewer-control.json').read_text())
        directories.extend(saved.get('model_directories', []))
    except (OSError, ValueError):
        pass
    return os.pathsep.join(dict.fromkeys(str(d) for d in directories if d))


def scan_models(spec: Optional[str], hub: Optional[Path] = None,
                limit: int = 200) -> Dict[str, Any]:
    """
    Every GGUF model under the directories in spec (os.pathsep-separated) and
    the hub cache. A split model is one entry (its first part, which is what
    llama-server is given); projectors are never entries; a file reached two
    ways is listed once. Models that cannot be used are returned separately
    with the reason, so an interrupted download is explained, not hidden.
    """
    candidates: List[tuple] = []
    excluded: List[Dict[str, Any]] = []
    searched: List[str] = []
    for entry in (spec or "").split(os.pathsep):
        if not entry.strip():
            continue
        folder = Path(entry.strip()).expanduser()
        if not folder.is_dir():
            excluded.append({"path": str(folder), "label": folder.name or str(folder),
                             "reason": "configured directory not found", "source": SOURCE_DIRS})
            continue
        searched.append(str(folder))
        candidates.extend((path, SOURCE_DIRS, "") for path in _walk_gguf(folder, _MAX_DEPTH))
    if hub is not None:
        hub = Path(hub).expanduser()
        if hub.is_dir():
            searched.append(str(hub))
            candidates.extend((path, SOURCE_HF, repo) for path, repo in _hub_files(hub))

    models: List[Dict[str, Any]] = []
    seen = set()
    for path, source, repo in candidates:
        name = path.name
        if is_projector(name):
            continue
        shard = shard_numbers(name)
        if shard and shard[0] != 1:
            first = shard_paths(path)[0]
            key = file_identity(first)
            if not first.exists() and key not in seen:
                seen.add(key)
                excluded.append({"path": str(first), "label": display_stem(name),
                                 "reason": "incomplete: first part missing", "source": source})
            continue
        key = file_identity(path)
        if key in seen:
            continue
        seen.add(key)
        problem = gguf_problem(path) or appraisal_model_problem(path)
        if problem:
            excluded.append({"path": str(path), "label": display_stem(name),
                             "reason": problem, "source": source})
            continue
        if len(models) >= limit:
            break
        item = {"id": str(path), "model": str(path), "aliases": [], "source": source,
                "repo": repo}
        item.update(model_file_details(path))
        models.append(item)
    _label_models(models)
    return {"models": models, "excluded": excluded, "searched": searched}


def discover_gguf_models(spec: Optional[str], limit: int = 200,
                         hub: Optional[Path] = None) -> List[Path]:
    """Paths of the usable GGUF models scan_models finds (first parts only)."""
    return [Path(item["model"]) for item in scan_models(spec, hub, limit)["models"]]


def discovered_model_choices(spec: Optional[str], hub: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Dropdown entries for discovered models (uncached; see ModelCatalogue)."""
    return scan_models(spec, hub)["models"]


class ModelCatalogue:
    """
    Cached discovery. The scan runs on first use, when the searched locations
    change, and when refresh is asked for (the browser's Refresh button);
    never on a timer. Concurrent callers share one scan.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._key: Optional[tuple] = None
        self._result: Optional[Dict[str, Any]] = None

    def scan(self, spec: Optional[str], hub: Optional[Path], refresh: bool = False) -> Dict[str, Any]:
        key = (spec or "", str(hub) if hub is not None else "")
        with self._lock:
            if refresh or self._result is None or self._key != key:
                result = scan_models(spec, hub)
                result["scanned_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                self._result, self._key = result, key
            return {"models": [dict(m) for m in self._result["models"]],
                    "excluded": [dict(e) for e in self._result["excluded"]],
                    "searched": list(self._result["searched"]),
                    "scanned_at": self._result["scanned_at"]}

    def invalidate(self) -> None:
        with self._lock:
            self._result = None


# ---------------------------------------------------------------------------
# Remembered selection
# ---------------------------------------------------------------------------
# The model last loaded from the browser is remembered so the selector can
# mark it after a restart. It is never loaded because it is remembered: the
# launcher decides what loads at startup. Only the model path and a time are
# stored.

def remember_model(record: Optional[Path], model_id: str) -> bool:
    if record is None or not model_id:
        return False
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        tmp = record.with_name(record.name + ".tmp")
        tmp.write_text(json.dumps({"model": model_id,
                                   "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S")}),
                       encoding="utf-8")
        os.replace(tmp, record)
        return True
    except OSError:
        return False


def remembered_model(record: Optional[Path]) -> str:
    if record is None:
        return ""
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    value = data.get("model") if isinstance(data, dict) else None
    return value if isinstance(value, str) else ""


# ---------------------------------------------------------------------------
# External servers
# ---------------------------------------------------------------------------

def external_switch_command(model_id: str, projector: Optional[str] = None) -> str:
    """
    The command a user can run themselves to serve model_id from an external
    llama-server. The app never runs it and never stops an external server.
    """
    command = ["./start_llama_server.sh", "--model", model_id]
    if projector:
        command += ["--mmproj", projector]
    return " ".join(shlex.quote(part) for part in command)
