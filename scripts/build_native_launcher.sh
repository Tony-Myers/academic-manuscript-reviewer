#!/bin/bash
# Build a native control-window candidate. It never installs over, registers,
# launches or replaces an existing launcher, and never starts or stops a service.
#
#   scripts/build_native_launcher.sh              normal candidate
#   scripts/build_native_launcher.sh --isolated   isolated test candidate (8093)
#
# Output: local_results/launcher-candidate/native/<name>.app
set -eu
PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:-normal}"
case "$MODE" in
  normal)
    NAME="Reviewer Launcher (Native Candidate)"
    BUNDLE_ID="local.academicmanuscriptreviewer.launcher"
    ISOLATED=false ;;
  --isolated)
    NAME="Reviewer Launcher (Isolated Test)"
    BUNDLE_ID="local.academicmanuscriptreviewer.launcher.isolated"
    ISOLATED=true ;;
  *) echo "Usage: $0 [--isolated]" >&2; exit 2 ;;
esac

if command -v xcrun >/dev/null 2>&1 && xcrun --find swiftc >/dev/null 2>&1; then
  SWIFTC=(xcrun swiftc)
elif command -v swiftc >/dev/null 2>&1; then
  SWIFTC=(swiftc)
else
  echo "The Swift compiler was not found. Install the Xcode Command Line Tools with: xcode-select --install" >&2
  exit 1
fi

SOURCE="$PROJECT_DIR/scripts/native_launcher/main.swift"
OUT_DIR="$PROJECT_DIR/local_results/launcher-candidate/native"
DEST="$OUT_DIR/$NAME.app"
BUILD="$(mktemp -d -t reviewer-launcher)"
trap 'rm -rf "$BUILD"' EXIT

BUNDLE="$BUILD/$NAME.app"
mkdir -p "$BUNDLE/Contents/MacOS" "$BUNDLE/Contents/Resources"
"${SWIFTC[@]}" -O -swift-version 5 -framework AppKit -o "$BUNDLE/Contents/MacOS/ReviewerLauncher" "$SOURCE"

xml_escape() {
  local value="$1"
  value="${value//&/&amp;}"; value="${value//</&lt;}"; value="${value//>/&gt;}"
  printf '%s' "$value"
}

cat > "$BUNDLE/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key><string>en-GB</string>
  <key>CFBundleExecutable</key><string>ReviewerLauncher</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleName</key><string>$(xml_escape "$NAME")</string>
  <key>CFBundleDisplayName</key><string>$(xml_escape "$NAME")</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>ReviewerProjectPath</key><string>$(xml_escape "$PROJECT_DIR")</string>
  <key>ReviewerIsolated</key><$ISOLATED/>
</dict>
</plist>
PLIST
plutil -lint "$BUNDLE/Contents/Info.plist" >/dev/null
codesign --force --sign - "$BUNDLE"

mkdir -p "$OUT_DIR"
# Replace only this candidate's own previous build inside local_results.
if [ -d "$DEST" ]; then mv "$DEST" "$BUILD/previous.app"; fi
mv "$BUNDLE" "$DEST"
printf 'Built candidate only (not installed or launched): %s\n' "$DEST"
