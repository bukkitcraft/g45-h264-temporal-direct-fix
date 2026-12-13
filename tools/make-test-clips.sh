#!/bin/sh
# Generate two tiny 720p60 H.264 clips that differ ONLY in the B-frame direct mode.
# On an unpatched g45-h264 driver the "temporal" clip hangs the BSD ring within ~10 frames,
# the "spatial" clip plays fine.
#
#   ./make-test-clips.sh            -> d_temporal.mp4 d_spatial.mp4
#   LIBVA_DRIVER_NAME=i965 mpv --hwdec=vaapi-copy --vo=null --untimed d_temporal.mp4
#   journalctl -k | grep "GPU HANG"
set -e
for d in temporal spatial; do
  ffmpeg -v error -y -f lavfi -i "testsrc2=size=1280x720:rate=60" -vf "noise=alls=25:allf=t+u" -t 6 \
    -c:v libx264 -profile:v high -level 4.0 -preset veryfast -b:v 6M -bf 3 -refs 4 -g 120 \
    -x264-params "direct=$d:weightb=1" -pix_fmt yuv420p -an "d_$d.mp4"
done
ls -l d_temporal.mp4 d_spatial.mp4
