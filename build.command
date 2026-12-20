#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
if [ ! -d /Applications/Xcode.app/Contents/Developer ]; then
    echo "Building from source requires Xcode in Applications."
    exit 1
fi
dir="$(mktemp -d "${TMPDIR:-/tmp}/DropDeckPreview.XXXXXXXX")"
echo "Building an isolated preview in $dir"
/usr/bin/python3 -I -B Source/build.py "$dir"
/usr/bin/open "$dir/DropDeck Preview.app"
