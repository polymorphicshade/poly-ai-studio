#!/bin/sh
# Becomes user 1000, in the group that the host's graphics devices belong to: its number is different on every system.
set -eu
groups=1000
for device in /dev/dri/renderD* /dev/nvidia*; do
    [ -c "$device" ] || continue
    group=$(stat -c %g "$device")
    [ "$group" = 0 ] || groups="$groups,$group"
done
[ -e /dev/dri ] || echo "No /dev/dri here: Blender will draw on the processor, slowly. See the README of the Blender service"
[ -e /dev/nvidia-modeset ] || echo "No /dev/nvidia-modeset here. If the picture is slow, run this on the host and start again: sudo nvidia-modprobe --modeset"
exec setpriv --reuid=1000 --regid=1000 --groups="$groups" --no-new-privs \
    selkies session --runtime-dir=/run/user/1000 --unix-socket=/run/blender/stream.sock \
        --session="sleep infinity" --wayland-session="sleep infinity"
