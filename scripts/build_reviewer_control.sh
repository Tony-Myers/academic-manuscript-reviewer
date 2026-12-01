#!/bin/bash
# Build a separate candidate. Never installs over or launches an existing app.
set -eu
PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:-normal}"
case "$MODE" in
  normal) NAME="Reviewer Control"; BUNDLE_ID="local.academicmanuscriptreviewer.control"; ISOLATED=false ;;
  --isolated) NAME="Reviewer Control Isolated"; BUNDLE_ID="local.academicmanuscriptreviewer.control.isolated"; ISOLATED=true ;;
  *) echo "Usage: $0 [--isolated]" >&2; exit 2 ;;
esac
DEST="$PROJECT_DIR/local_results/launcher-candidate/$NAME.app"
mkdir -p "$(dirname "$DEST")"
SOURCE_FILE="$(mktemp -t reviewer-control)"
trap 'rm -f "$SOURCE_FILE"' EXIT
python3 - "$PROJECT_DIR" "$SOURCE_FILE" "$ISOLATED" <<'PY'
import sys
from pathlib import Path
root=Path(sys.argv[1])
source=(root/'scripts/reviewer_control.applescript').read_text()
source=source.replace('__PROJECT_PATH__',str(root).replace('\\','\\\\').replace('"','\\"'))
source=source.replace('__ISOLATED_MODE__',sys.argv[3])
Path(sys.argv[2]).write_text(source)
PY
osacompile -o "$DEST" "$SOURCE_FILE"
python3 - "$DEST/Contents/Info.plist" "$BUNDLE_ID" "$NAME" <<'PY'
import plistlib,sys
from pathlib import Path
path=Path(sys.argv[1]);info=plistlib.loads(path.read_bytes())
info.update(CFBundleIdentifier=sys.argv[2],CFBundleName=sys.argv[3],CFBundleDisplayName=sys.argv[3])
path.write_bytes(plistlib.dumps(info))
PY
codesign --force --sign - "$DEST"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$DEST"
printf 'Built candidate only: %s\n' "$DEST"
