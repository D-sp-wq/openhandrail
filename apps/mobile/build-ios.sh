#!/usr/bin/env bash
# Run on a Mac with the Apple Development identity and registered device profiles installed.
set -euo pipefail
cd "$(dirname "$0")"
if [[ "$(uname -s)" != Darwin ]]; then echo "Requires macOS and Xcode" >&2; exit 1; fi
: "$APPLE_TEAM_ID"
export EXPO_NO_TELEMETRY=1 NODE_ENV=production
npx --no-install expo prebuild --platform ios --no-install
(cd ios && pod install)
dest="$(cd ../.. && pwd)/dist/ios"
mkdir -p "$dest"
xcodebuild -workspace ios/OpenHandrail.xcworkspace -scheme OpenHandrail -configuration Release \
  -destination 'generic/platform=iOS' -archivePath "$dest/OpenHandrail.xcarchive" \
  DEVELOPMENT_TEAM="$APPLE_TEAM_ID" archive
plutil -create xml1 "$dest/ExportOptions.plist"
plutil -insert method -string debugging "$dest/ExportOptions.plist"
plutil -insert teamID -string "$APPLE_TEAM_ID" "$dest/ExportOptions.plist"
xcodebuild -exportArchive -archivePath "$dest/OpenHandrail.xcarchive" \
  -exportOptionsPlist "$dest/ExportOptions.plist" -exportPath "$dest/install"
