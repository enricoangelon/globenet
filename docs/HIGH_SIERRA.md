# Running current Chromium on macOS 10.13 High Sierra

## Where things stand

| | |
|---|---|
| Target | macOS 10.13.6 High Sierra or newer, Intel x86_64 only (High Sierra does not run on Apple Silicon) |
| Last Google release for 10.13 | Chrome 116 (2023) |
| Pinned Chromium | 159.0.8154.34, which builds with `mac_deployment_target = "13.0"` |
| Gap | five macOS releases of API: 10.14, 10.15, 11, 12 and 13 |
| Globenet build | none yet |

Upstream raises the floor in two steps. First `mac_min_system_version` goes up, which only blocks launch. Later `mac_deployment_target` goes up, after which upstream code stops checking for older systems and calls newer APIs directly. Chromium 150 was the last release for macOS 12 (see `chrome/browser/obsolete_system/obsolete_system_mac.cc`). Every API from 10.14 to 13.0 that Chromium 159 uses now needs a fallback for 10.13.

**Prior work.** [Chromium Legacy](https://github.com/blueboxd/chromium-legacy) did this work for Mac OS X 10.7 to 10.14 as a git fork. Its last stable build was Chromium 124 (May 2024), and its last code push was in April 2025. Its commit history shows the kind of work involved, which is mostly small changes repeated in many places: *guard `VTIsHardwareDecodeSupported()`*, *weaken CryptoTokenKit.framework*, *avoid using `[NSWindow convertPointFromScreen:]`*. It is the best map of what breaks. It also shows how much maintenance this takes, since one person keeping a fork current eventually stopped.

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
- Start it on real 10.13 hardware or a VM. GitHub has no 10.13 runners, so this step is manual.
- Expect GPU trouble. Chromium's graphics stack (ANGLE on Metal, Skia Graphite, Dawn) expects recent Metal. Falling back to software rendering (SwiftShader) may be the first milestone.

### Phase 4: make it a product

Release builds, an update path, and the work in [ROADMAP.md](ROADMAP.md).

## Risks to settle early

- **SDK floor.** Official Chromium 159 builds use the macOS 27.0 SDK (Xcode 27, Apple Silicon hosts only). Intel hosts need Xcode 26.x with the 26.5 SDK. Whether those SDKs still link a binary with a 10.13 deployment target has not been tested. The first audit build answers this.
- **Size of the job.** Five macOS releases of API is a much bigger gap than the one Chromium Legacy started from. Expect hundreds of call sites.
- **Security.** Apple no longer ships security updates for 10.13. A current browser still protects against web threats much better than an old one, but the OS underneath stays vulnerable.
- **Services Google does not offer to forks.** Widevine DRM (Netflix and the like) needs a license from Google. Sync, Safe Browsing and other Google APIs need API keys that Google does not give to redistributed builds.
