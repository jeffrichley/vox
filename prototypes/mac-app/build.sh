#!/bin/bash
# PROTOTYPE, throwaway. ./build.sh VERSION -> build/VERSION/vox.app, signed with a local certificate.
set -euo pipefail
cd "$(dirname "$0")"
V=$1
ID=dev.vox.prototype.bundle
APP=$PWD/build/$V/vox.app
KEYS=$PWD/build/signing
KC=$KEYS/vox-prototype.keychain-db
LOGIN=$HOME/Library/Keychains/login.keychain-db

# --- one certificate, made once, in its own keychain: the same one must sign every build ---
if [ ! -f "$KC" ]; then
  mkdir -p "$KEYS"
  cat > "$KEYS/c.cnf" <<C
[req]
distinguished_name=dn
x509_extensions=v3
prompt=no
[dn]
CN=vox prototype signing
[v3]
basicConstraints=critical,CA:false
keyUsage=critical,digitalSignature
extendedKeyUsage=critical,codeSigning
C
  /usr/bin/openssl req -x509 -newkey rsa:2048 -nodes -days 365 -config "$KEYS/c.cnf" \
    -keyout "$KEYS/k.pem" -out "$KEYS/c.pem" 2>/dev/null
  /usr/bin/openssl pkcs12 -export -inkey "$KEYS/k.pem" -in "$KEYS/c.pem" -out "$KEYS/i.p12" -passout pass:proto
  security create-keychain -p proto "$KC"
  security unlock-keychain -p proto "$KC"
  security import "$KEYS/i.p12" -k "$KC" -P proto -T /usr/bin/codesign
  security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k proto "$KC" >/dev/null
fi

# --- bundle ---
rm -rf "build/$V"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cat > "$APP/Contents/Info.plist" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>$ID</string>
<key>CFBundleName</key><string>vox</string>
<key>CFBundleDisplayName</key><string>vox</string>
<key>CFBundleExecutable</key><string>vox</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>$V</string>
<key>CFBundleVersion</key><string>$V</string>
<key>LSMinimumSystemVersion</key><string>13.0</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSMicrophoneUsageDescription</key><string>vox turns your speech into text on this Mac.</string>
</dict></plist>
P
swiftc -O -target arm64-apple-macos13.0 -Xlinker -reproducible App.swift -o "$APP/Contents/MacOS/vox"
PY=$(uv python find --managed-python 3.12)
cp -R "$(cd "$(dirname "$PY")/.." && pwd -P)" "$APP/Contents/Resources/python"
BPY=$APP/Contents/Resources/python/bin/python3.12
rm -f "$APP"/Contents/Resources/python/lib/python3.12/EXTERNALLY-MANAGED
uv pip install -q --python "$BPY" --link-mode copy numpy sherpa-onnx sounddevice \
  pyobjc-framework-Quartz pyobjc-framework-Cocoa pyobjc-framework-ApplicationServices pyobjc-framework-AVFoundation
cp daemon.py "$APP/Contents/Resources/"
echo "build $V" > "$APP/Contents/Resources/build.txt"
"$BPY" -I -m compileall -q "$APP/Contents/Resources/python/lib/python3.12" || true

# --- sign: every Mach-O inside first, then the app, with the hardened runtime that notarization needs ---
cat > "$KEYS/ent.plist" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>com.apple.security.device.audio-input</key><true/>
<key>com.apple.security.cs.disable-library-validation</key><true/>
</dict></plist>
P
security unlock-keychain -p proto "$KC"
trap 'security list-keychains -d user -s "$LOGIN"' EXIT   # codesign only looks in listed keychains
security list-keychains -d user -s "$LOGIN" "$KC"
H=$(security find-identity -p codesigning "$KC" | awk '/1\)/{print $2; exit}')
SIGN=(codesign -f -s "$H" --keychain "$KC" -o runtime --timestamp=none)
find "$APP/Contents/Resources" -type f \( -name '*.so' -o -name '*.dylib' -o -perm -100 \) -print0 |
  while IFS= read -r -d '' f; do
    if file -b "$f" | grep -q Mach-O; then "${SIGN[@]}" --entitlements "$KEYS/ent.plist" "$f" 2>/dev/null; fi
  done
"${SIGN[@]}" --entitlements "$KEYS/ent.plist" "$APP"
codesign --verify --deep --strict "$APP"
codesign -d -r- "$APP"
du -sh "$APP"
