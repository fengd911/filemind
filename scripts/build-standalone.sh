#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
BACKEND_DIR="$REPO_DIR/backend"
TAURI_DIR="$REPO_DIR/src-tauri"
RESOURCES_BACKEND="$TAURI_DIR/resources/backend"

export PATH="$HOME/.cargo/bin:$PATH"

echo "==> Building slim PyInstaller --onedir backend"
cd "$BACKEND_DIR"
rm -rf "$BACKEND_DIR/dist/filemind-backend" "$BACKEND_DIR/build/filemind-backend"
PYINSTALLER_CONFIG_DIR="${PYINSTALLER_CONFIG_DIR:-/tmp/pyinstaller_cache}" uv run --offline pyinstaller \
  --noconfirm --clean --onedir \
  --name filemind-backend \
  --paths . \
  --collect-data jieba \
  --collect-data pypinyin \
  --collect-submodules uvicorn \
  --collect-all watchdog \
  --collect-binaries blake3 \
  --collect-binaries rapidfuzz \
  --hidden-import mammoth \
  --hidden-import pypdf \
  --hidden-import docx \
  --hidden-import openpyxl \
  --hidden-import pptx \
  --hidden-import send2trash \
  --hidden-import send2trash.plat_osx \
  --hidden-import send2trash.plat_osx_pyobjc \
  --hidden-import send2trash.plat_osx_ctypes \
  run_sidecar.py

rm -rf "$RESOURCES_BACKEND"
mkdir -p "$RESOURCES_BACKEND"
cp -R "$BACKEND_DIR/dist/filemind-backend/"* "$RESOURCES_BACKEND/"
chmod +x "$RESOURCES_BACKEND/filemind-backend"
echo "==> Backend copied to $RESOURCES_BACKEND"

echo "==> Building standalone Tauri FileMind.app"
cd "$REPO_DIR"
npm run tauri build -- --bundles app

VERSION="$(node -p "require('$REPO_DIR/package.json').version")"
APP_PATH="$TAURI_DIR/target/release/bundle/macos/FileMind.app"
DMG_DIR="$TAURI_DIR/target/release/bundle/dmg"
DMG_PATH="$DMG_DIR/FileMind_${VERSION}_aarch64_standalone.dmg"

echo "==> Ad-hoc signing nested libraries and FileMind.app"
xattr -cr "$APP_PATH"
find "$APP_PATH/Contents/Resources" -type f \( -name "*.dylib" -o -name "*.so" \) -print0 | \
  while IFS= read -r -d '' lib; do
    codesign --force --sign - "$lib" >/dev/null
  done
if [[ -f "$APP_PATH/Contents/Resources/backend/filemind-backend" ]]; then
  codesign --force --sign - "$APP_PATH/Contents/Resources/backend/filemind-backend" >/dev/null
fi
if [[ -f "$APP_PATH/Contents/Resources/resources/backend/filemind-backend" ]]; then
  codesign --force --sign - "$APP_PATH/Contents/Resources/resources/backend/filemind-backend" >/dev/null
fi
codesign --force --deep --sign - "$APP_PATH"
codesign --verify --deep --strict --verbose=2 "$APP_PATH"

mkdir -p "$DMG_DIR"
rm -f "$DMG_PATH"

echo "==> Packaging standalone DMG"
hdiutil create \
  -volname FileMind \
  -srcfolder "$APP_PATH" \
  -ov -format UDZO \
  "$DMG_PATH"

echo "==> Done!"
echo "    App: $APP_PATH"
echo "    DMG: $DMG_PATH"
