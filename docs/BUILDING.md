# Building Globenet

> [!NOTE]
> This procedure has not been run end to end yet. Fix this page when a step turns out different.

## What you need

- A Mac on a current macOS. High Sierra itself cannot build current Chromium.
  - **Apple Silicon (recommended):** Xcode 27 with the macOS 27.0 SDK. The build cross-compiles to x86_64 (`target_cpu = "x64"` in `flags.gn`).
  - **Intel:** Xcode 26.x with the macOS 26.5 SDK. Xcode 27 does not run on Intel Macs.
- About 100 GB of free disk and 16 GB of RAM or more. A first build takes several hours.
- [depot_tools](https://chromium.googlesource.com/chromium/tools/depot_tools) on your `PATH`.
- Python 3.9+ and git.

GitHub's hosted macOS runners have neither the disk space nor the 6-hour job limit a Chromium build needs. CI builds need a self-hosted Mac runner (see `.github/workflows/build-macos.yml`).

## Steps

```sh
# 1. Get Chromium at the pinned version (a shallow checkout without history).
python3 tools/globenet.py fetch --dir ~/globenet-chromium

# 2. Add the overlay and the patches (one git commit per patch).
python3 tools/globenet.py apply --dir ~/globenet-chromium/src

# 3. Configure and build.
cd ~/globenet-chromium/src
mkdir -p out/Release
cp /path/to/globenet/flags.gn out/Release/args.gn
gn gen out/Release
autoninja -C out/Release chrome
```

The app ends up at `out/Release/Globenet.app`.

## The audit build (step 1 of the High Sierra work)

Use the same steps with the audit flags. The build then continues past availability problems and records them all:

```sh
mkdir -p out/Audit
cat /path/to/globenet/flags.gn /path/to/globenet/flags.audit.gn > out/Audit/args.gn
gn gen out/Audit
autoninja -C out/Audit chrome -k 0 2>&1 | tee audit.log
python3 /path/to/globenet/tools/globenet.py availability-report audit.log > worklist.md
```

## Moving to a new Chromium version

```sh
python3 tools/globenet.py reset --dir ~/globenet-chromium/src
python3 tools/globenet.py fetch --dir ~/globenet-chromium      # syncs to the new pin
python3 tools/globenet.py apply --dir ~/globenet-chromium/src
```
