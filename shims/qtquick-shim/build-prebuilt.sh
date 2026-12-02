#!/bin/sh
# build-prebuilt.sh <outdir>: libjfglass.so for the Jellyfin flatpak, built in the flatpak SDK
# of its runtime, so it matches that Qt exactly and needs no compiler on the user's machine.
# The release CI (.github/workflows/prebuilt.yml) runs it and checks the result against
# prebuilt.json, which pins its sha256 (appglass downloads it from the release, then checks it).
# Needs flatpak and the SDK: flatpak install flathub org.kde.Sdk//6.11
set -eu
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$1"
out=$(cd "$1" && pwd)
SDK=org.kde.Sdk//6.11
FILE=libjfglass-kde6.11-x86_64.so
# a fixed build dir and source path: the same bytes on every machine
flatpak run --filesystem="$here:ro" --filesystem="$out" --command=sh "$SDK" -ec '
d=/tmp/jfglass-build
rm -rf "$d"; mkdir -p "$d"; cd "$d"
cp "$1/jfglass.cpp" .
"$(pkg-config --variable=libexecdir Qt6Core)/moc" jfglass.cpp -o jfglass.moc
g++ -std=c++17 -O2 -fPIC -shared -o libjfglass.so jfglass.cpp \
    $(pkg-config --cflags --libs Qt6Quick Qt6Qml Qt6Gui Qt6Core) -ldl
cp libjfglass.so "$2/$3"
' sh "$here" "$out" "$FILE"
sha256sum "$out/$FILE"
