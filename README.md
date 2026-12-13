# g45-h264 temporal-direct fix

A small patch for the [`g45-h264` branch of intel-vaapi-driver](https://bitbucket.org/alium/g45-h264)
(`libva-intel-driver-g45-h264` 2.4.1) that stops **Intel GM45 / GMA 4500MHD (PCI `8086:2a42`)
from hanging its video decoder on real-world H.264 streams**.

## The problem

H.264 hardware decoding on GM45 through VA-API works, but on many real videos (YouTube 720p60 in
particular) the GPU hangs after a few frames:

```
i915 0000:00:02.0: [drm] GPU HANG: ecode 4:4:74080006, in mpv [..]
i915 0000:00:02.0: [drm] GT0: Resetting chip for stopped heartbeat on vcs0
```

The picture freezes for several seconds, the screen shows a green frame after the reset, and it
happens again a few seconds later.

## Root cause

The BSD (video decode) ring hangs on **every B slice that uses temporal direct prediction**
(`direct_spatial_mv_pred_flag == 0`). It does not finish the slice, and the hang detector resets
the chip. The command it is stuck on (`0x74080006`, `AVC_BSD_OBJECT`) is just the *next*
command in the ring (the "phantom slice" after the real one); the real slice is the one that never
completes.

x264 and YouTube's encoders choose the direct mode **per frame** (`direct=auto`). Measured on
original (stream-copied, not re-encoded) YouTube streams:

| stream                  | B slices | temporal-direct B slices |
|-------------------------|---------:|-------------------------:|
| 720p60, game capture    | 464      | 49 (11 %)                |
| 720p60, other video 1   | 446      | 124 (28 %)               |
| 720p60, other video 2   | 398      | 44 (11 %)                |
| 720p60, other video 3   | 495      | 101 (20 %)               |
| 720p30 (itag 136)       | 207      | 3 (1.4 %)                |
| 720p25 (itag 136)       | 151      | 4 (2.6 %)                |

So even 30 fps videos can occasionally hit it.

### Reproduce in seconds, offline

`tools/make-test-clips.sh` makes two tiny clips that differ only in `x264 direct=temporal|spatial`:

* spatial clip: 360 frames, 0 hangs
* temporal clip: hangs within ~10 frames, every time

Things that were tried and are **not** the cause (the clip still hangs): implicit weighted
prediction, B-pyramid, 8x8 transform, CABAC vs CAVLC, Main vs High profile, 1 reference frame,
large POC values (ffmpeg's `65536+` offset), uninitialised direct-MV buffers, the BSD "ignore error"
bits, larger BSD row-store / DMV buffers.

`tools/decode_i915_error.py` decodes the batch/ring buffers from `/sys/class/drm/card0/error`
(zlib + ascii85 + byte-swapped words), which is how the offending command stream was inspected.

## The fix (workaround)

`patches/0001-g45-temporal-direct-fallback.patch` makes the G4x `AVC_BSD_OBJECT` writer set
`direct_spatial_mv_pred_flag` for every B slice, i.e. **temporal-direct slices are decoded as
spatial-direct**. This is *not* bit-exact for those slices, because the motion vectors of
direct/skip macroblocks come out different, but it never hangs.

Measured against ffmpeg software decoding (600 frames each, original YouTube 720p60 streams,
GPU output vs software output, PSNR of NV12):

| clip   | hangs, unpatched | hangs, patched | frames bit-exact | other frames (mean PSNR) | worst frame |
|--------|-----------------:|---------------:|-----------------:|-------------------------:|------------:|
| clip A | 4                | 0              | 600 / 600        | -                        | -           |
| clip B | -                | 0              | 503 / 600        | 31.7 dB                  | 27.6 dB     |
| clip C | -                | 0              | 560 / 600        | 40.1 dB                  | 29.4 dB     |
| clip D | -                | 0              | 544 / 600        | 53.6 dB                  | 38.4 dB     |

(Unpatched clip A: 44 / 600 frames identical, mean 17.6 dB, green frames after the resets.)
The errors are confined to frames with temporal-direct slices and, because most of those are
non-reference B frames, do not propagate.

A proper fix would need the correct temporal-direct setup for the BSD unit. The public
documentation for the G45 BSD AVC state could not be reached while writing this, so that part is
still open. Contributions welcome.

Environment switches (read once per process):

| variable                   | effect                                                              |
|----------------------------|---------------------------------------------------------------------|
| `G45_EXACT_TEMPORAL=1`     | disable the workaround (old behaviour, hangs on temporal-direct)    |
| `G45_SKIP_NONREF_ILDB=1`   | skip the in-loop deblocking filter on non-reference pictures (~8 % faster, slightly softer B frames; off by default) |

## Build and install (Debian/Ubuntu-style, x86_64)

```sh
# get the g45-h264 sources (intel-driver-g45-h264-2.4.1.tar.gz from the Bitbucket downloads page)
tar xzf intel-driver-g45-h264-2.4.1.tar.gz
cd intel-vaapi-driver
patch -p1 < /path/to/patches/0001-g45-temporal-direct-fallback.patch
./autogen.sh --prefix=/usr --libdir=/usr/lib/x86_64-linux-gnu
make -j2
# try it without installing:
mkdir -p /tmp/dri && cp src/.libs/i965_drv_video.so /tmp/dri/
LIBVA_DRIVER_NAME=i965 LIBVA_DRIVERS_PATH=/tmp/dri mpv --hwdec=vaapi-copy video.mp4
# install (back up the old one first):
sudo install -m 644 src/.libs/i965_drv_video.so /usr/lib/x86_64-linux-gnu/dri/i965_drv_video.so
```

## What else was measured (GM45, Core 2 Duo T6600)

* On G45 the BSD only does entropy decoding. Motion compensation, inverse transform and the
  deblocking filter run as EU kernels on the **render engine (RCS)**, which is the bottleneck:
  about 13 ms per 720p frame.
* Throughput with mpv (`--hwdec=vaapi-copy`, `--untimed`): real YouTube 720p60 about 61 frames/s
  (66 with `G45_SKIP_NONREF_ILDB=1`), noisy 1080p30 about 29, noisy 1080p60 about 35. 720p60 is
  therefore at the limit of the chip; 1080p60 is out of reach.
* The `GCFGC` render-clock field already reads `0xD` (above the documented 533 MHz value `0xC`),
  so there is no headroom to find there. Nothing was written to it.
* Reading frames back through the GTT mapping is not the bottleneck: using SSE4.1 `MOVNTDQA` loads
  and marking the VA image buffer as snooped changed nothing end to end, so those experiments are
  not included.

## Status / caveats

* Tested on one machine: Dell laptop with GM45, Debian 13 (kernel 6.12, which also needed a
  separate out-of-tree fix for a gen4 `MI_SET_CONTEXT` hang; that is not part of this repository).
* Only the G4x (GM45/G45) BSD path is changed. The Ironlake path is untouched.
* Not endorsed by Intel or by the original authors of the g45-h264 branch.

## License

`LICENSE` is the unmodified `COPYING` of the upstream intel-vaapi-driver; the patch and tools in this
repository are offered under the same terms.

## Credits

* Intel and the intel-vaapi-driver contributors; the `g45-h264` branch and Arch package
  maintainers who kept this hardware path alive.
