#!/bin/sh
# image/src/pcvr/q2pcvr.frag -> image/src/pcvr/*.spv (needs glslangValidator).  "check": compare with the ones there instead.
# SteamVR asks for the entry point by the name PS_DISTORT.
cd "$(dirname "$0")/../image/src/pcvr" || exit 1
o=.; [ "$1" = check ] && o=$(mktemp -d)
b() { glslangValidator -V --target-env vulkan1.0 -e PS_DISTORT --source-entrypoint main $2 -o "$o/$1.spv" q2pcvr.frag; }
b q2pcvr_se2 "" && b q2pcvr_layered -DMENU || exit 1
n=-DNEWER; q=../../../quest3s; [ "$1" = check ] && q=$o; o=$q; b pcvr_se2 "$n" && b pcvr_layered "$n -DMENU" || exit 1
[ "$1" = check ] || exit 0
for f in q2pcvr_se2 q2pcvr_layered; do cmp "$o/$f.spv" $f.spv || exit 1; done; for f in pcvr_se2 pcvr_layered; do cmp "$o/$f.spv" ../../../quest3s/$f.spv || exit 1; done; echo "ok: shaders match their source"
