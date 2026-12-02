# Roadmap

## Now: foundation (done)

- [x] Patch series layout, version pin, GN flags, overlay
- [x] `tools/globenet.py`: check, rebase, apply, export, reset, availability report
- [x] CI: series check on every push, daily upstream rebase that opens a PR or an issue
- [x] Branding basics: product name, bundle ID, profile directory
- [x] No "macOS is obsolete" infobar

## Next: first High Sierra build

- [ ] First audit build on a Mac, and the worklist it produces (see [HIGH_SIERRA.md](HIGH_SIERRA.md))
- [ ] Find out whether the 27.0 / 26.5 SDKs can link for a 10.13 target
- [ ] `overlay/globenet/compat/` library and its hook patch
- [ ] Weak-link the frameworks that do not exist on 10.13
- [ ] Guards and fallbacks, one patch per area
- [ ] First launch on the test iMac (Late 2009, no Metal) with software rendering
- [ ] Try GPU acceleration on the test iMac over OpenGL (`--use-angle=gl`); if it works, make it the default on Macs without Metal
- [ ] A self-hosted Mac runner for `build-macos.yml`

## Later: a real product

- [ ] UI strings: replace "Chromium" in `chromium_strings.grd` and its translations. Every `.xtb` translation is keyed by a hash of the English text, so changing the English text without updating the translations makes every language fall back to English.
- [ ] Icons: `chrome/app/theme/chromium/mac/app.icns` and the product logos
- [ ] Keychain service name: unbranded builds use "Chromium Safe Storage", which a real Chromium install on the same Mac also uses
- [ ] Code signing and notarization (Developer ID). Unsigned apps need a right-click → Open on first launch.
- [ ] DMG packaging and GitHub Releases
- [ ] An update mechanism (for example Sparkle, in a release that still supports 10.13)
- [ ] Decide on privacy defaults. Starting from the ungoogled-chromium patches is an option.
