# Running current Chromium on macOS 10.13 High Sierra

## Where things stand

| | |
|---|---|
| Target | macOS 10.13.6 High Sierra or newer, Intel x86_64 only (High Sierra does not run on Apple Silicon) |
| Last Google release for 10.13 | Chrome 116 (2023) |
| Pinned Chromium | 159.0.8154.34, which builds with `mac_deployment_target = "13.0"` |
| Gap | five macOS releases of API: 10.14, 10.15, 11, 12 and 13 |
| Test machine | iMac10,1 (Late 2009): Core 2 Duo E7600 3.06 GHz, Radeon HD 4670 (no Metal), 16 GB, SSD, macOS 10.13.6 |
| Globenet build | none yet |

Upstream raises the floor in two steps. First `mac_min_system_version` goes up, which only blocks launch. Later `mac_deployment_target` goes up, after which upstream code stops checking for older systems and calls newer APIs directly. Chromium 150 was the last release for macOS 12 (see `chrome/browser/obsolete_system/obsolete_system_mac.cc`). Every API from 10.14 to 13.0 that Chromium 159 uses now needs a fallback for 10.13.

**Prior work.** [Chromium Legacy](https://github.com/blueboxd/chromium-legacy) did this work for Mac OS X 10.7 to 10.14 as a git fork. Its last stable build was Chromium 124 (May 2024), and its last code push was in April 2025. Its commit history shows the kind of work involved, which is mostly small changes repeated in many places: *guard `VTIsHardwareDecodeSupported()`*, *weaken CryptoTokenKit.framework*, *avoid using `[NSWindow convertPointFromScreen:]`*. It is the best map of what breaks. It also shows how much maintenance this takes, since one person keeping a fork current eventually stopped.

## The test machine: a Late 2009 iMac

Globenet's test Mac is an iMac10,1 (Late 2009) on macOS 10.13.6, with a Core 2 Duo E7600 at 3.06 GHz, an ATI Radeon HD 4670, 16 GB of memory and an SSD. Memory and disk are not a concern; the two-core CPU and the missing Metal are. That is about the oldest hardware High Sierra runs on, which makes it a good worst case: if Globenet works there, it works on every High Sierra Mac. Run `bash tools/mac-sysinfo.sh` on it to record the exact model, CPU flags, GPU and memory.

**CPU: should be fine.** All 2009 Core 2 Duo Macs use 45 nm "Penryn" chips (SSE4.1, but no SSE4.2, POPCNT or AVX). This was checked in the Chromium 159 source:

- For macOS 10.12+ targets, clang's default CPU is `penryn` (`clang/lib/Driver/ToolChains/Arch/X86.cpp`), and Chromium's Mac build config sets no `-march` of its own.
- V8 only requires SSE2 and detects newer instructions at run time (`v8/src/codegen/x64/assembler-x64.cc`).
- Skia builds its AVX2 and AVX-512 code in separate targets and uses it only when the CPU has those instructions.

Never add `-march`, `-mavx` or similar flags to `flags.gn`. If this Mac crashes with "Illegal instruction", some code assumes a newer CPU.

**GPU: no Metal, but OpenGL.** No 2009 Mac has a GPU that supports Metal, and Chromium's graphics on Mac default to Metal (ANGLE's Metal backend, Skia Graphite). There are two ways around that, and both should be tried:

1. **Software rendering, the automatic fallback.** ANGLE checks whether a Metal device exists before using it (`IsMetalDisplayAvailable()`), and the compositor has a Mac path that draws on the CPU (`components/viz/service/display_embedder/software_output_device_mac.cc`). With no Metal, Chromium should fall back to drawing on the CPU. Expect it to work, but slowly on two cores.
2. **OpenGL through ANGLE.** ANGLE's OpenGL backend for Mac is still compiled into Chromium 159 (`angle_enable_cgl = angle_enable_gl && is_mac` in `third_party/angle/gni/angle.gni`), and the `--use-angle=gl` switch selects it. The Radeon HD 4670 supports OpenGL 3.3 on macOS. If Chromium accepts that, this iMac gets GPU acceleration. Untested: Chromium may refuse GL on Mac in other places, and upstream may delete the backend in a later release, which would then need a patch or a GN arg to keep it.

Nobody has tried either path on a Mac without Metal yet. The first goal on this machine is to launch and browse; making it fast comes after that.

**It cannot build Chromium.** The newest Xcode that runs on High Sierra is far too old for Chromium, and two cores would take days. Build on a modern Mac and copy `Globenet.app` over.

**How to test a build on it:**

1. Copy the app over. It is not signed yet, so the first time, right-click it and choose **Open**.
2. Start it from Terminal to see its log: `Globenet.app/Contents/MacOS/Globenet --enable-logging=stderr`
3. If it fails to start, look for a crash report in `~/Library/Logs/DiagnosticReports`. A dyld message naming a missing symbol means an API that is newer than 10.13 got linked strongly.
4. If the window stays blank or flickers, add `--disable-gpu` to rule out the graphics fallback.
5. Try GPU acceleration over OpenGL with `--use-angle=gl`, then open `chrome://gpu` and check whether compositing says "Hardware accelerated".

## The plan

### Phase 1: get the worklist (needs one Mac build)

Build with the 10.13 target and with warnings not treated as errors (`flags.gn` plus `flags.audit.gn`). Clang reports every call to an API newer than the deployment target as `-Wunguarded-availability`. Continue past failures (`-k 0`) and turn the log into a worklist:

```sh
python3 tools/globenet.py availability-report audit.log > worklist.md
```

The report groups the APIs by the macOS version that introduced them, and the call sites by area. That list replaces guesswork about how big the port is.

Some problems do not show up as availability warnings:

- **Hard errors.** Static asserts, `#error` lines and SDK-version checks fail the build outright.
- **Whole frameworks missing on 10.13**, such as ScreenCaptureKit (12.3) and UserNotifications (10.14). These must be weak-linked (`-weak_framework`), or the app will not load at all.
- **Runtime-only problems.** Seatbelt sandbox profiles, GPU/Metal feature use, and code that checks `base::mac::MacOSMajorVersion()` and assumes it is at least 13 (it returns 10 on High Sierra).

### Phase 2: make it compile

Fix each worklist entry in this order of preference:

1. **A fallback in `overlay/globenet/compat/`.** If an API can be implemented on 10.13 (a C function, or an Objective-C method added at load time when the class lacks it), provide it there. Upstream code keeps calling the new API, so there is no patch at the call site.
2. **A guard at the call site.** `if (@available(macOS 10.15, *)) { new } else { old }`. Restore the old code path from the last Chromium release that supported that macOS, which is often in git history.
3. **Turn the feature off on 10.13.** For features that cannot work without new frameworks (screen capture via ScreenCaptureKit, passkeys and so on), disable them at run time on old systems.

Put each area's guards in one patch, for example `legacy-mac/guard-<area>.patch`, so a conflict affects one area only.

### Phase 3: make it launch and run on 10.13

- Confirm the binaries say `minos 10.13` (`otool -l <binary> | grep -A3 LC_BUILD_VERSION`).
- List imported symbols that are missing on 10.13 and are not weak (`dyld_info -imports`, or `nm -m`). Every one of them is a crash at launch.
- Start it on the 2009 test Mac. GitHub has no 10.13 runners, so this step is manual.
- Expect GPU trouble even on High Sierra Macs that do have Metal. Chromium's graphics stack (ANGLE on Metal, Skia Graphite, Dawn) assumes a recent Metal version. On the test Mac, which has no Metal at all, software rendering is the first milestone.

### Phase 4: make it a product

Release builds, an update path, and the work in [ROADMAP.md](ROADMAP.md).

## Risks to settle early

- **SDK floor.** Official Chromium 159 builds use the macOS 27.0 SDK (Xcode 27, Apple Silicon hosts only). Intel hosts need Xcode 26.x with the 26.5 SDK. Whether those SDKs still link a binary with a 10.13 deployment target has not been tested. The first audit build answers this.
- **Size of the job.** Five macOS releases of API is a much bigger gap than the one Chromium Legacy started from. Expect hundreds of call sites.
- **Security.** Apple no longer ships security updates for 10.13. A current browser still protects against web threats much better than an old one, but the OS underneath stays vulnerable.
- **Services Google does not offer to forks.** Widevine DRM (Netflix and the like) needs a license from Google. Sync, Safe Browsing and other Google APIs need API keys that Google does not give to redistributed builds.
