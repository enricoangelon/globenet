<img src="assets/icon.svg" width="64" height="64" alt="">

# Globenet

A Chromium-based browser for Macs running **macOS 10.13 High Sierra** and newer.

Google stopped supporting High Sierra after Chrome 116 (2023). Chromium 159 builds with a macOS 13.0 floor, so it will not start on a 10.13 Mac. Globenet tracks current Chromium and adds back what older macOS releases need.

> [!WARNING]
> **Status: pre-alpha, no build yet.** This repository has the patch system, the version pin, the build flags, branding and CI. It does **not** yet produce a browser that runs on High Sierra. See [the plan](docs/HIGH_SIERRA.md) for what that takes.

## How it works

Globenet is not a fork of the Chromium repository. It is a short list of changes kept on top of an exact Chromium release:

```
chromium_version.txt   the Chromium release we build (a git tag)
flags.gn               GN build args; the 10.13 target is set here, no patch needed
overlay/               new files copied into the Chromium tree (cannot conflict)
patches/series         patches applied in order, one concern each
tools/globenet.py      check, rebase, apply and export the series
```

Chromium is updated by changing `chromium_version.txt`, never by merging. A daily GitHub Action takes each new Chromium Stable release, replays every patch onto it with a real 3-way merge, and then:

- opens a pull request with the bumped version and refreshed patches, if everything applies;
- opens an issue that names the patches and files in conflict, if something does not.

No patch can be guaranteed to apply to every future Chromium release. The design aims for the next best thing: keep the surface that can conflict small, absorb what git can merge on its own, and report the rest on the same day. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains the rules that keep patches small.

## Quick start

Checking and rebasing the patches works on any OS with Python 3.9+ and git. These commands download only the files the patches touch, not the full Chromium tree:

```sh
python3 tools/globenet.py check                  # do all patches apply to the pinned version?
python3 tools/globenet.py latest                 # newest Chromium Stable for Mac
python3 tools/globenet.py rebase --to <version>  # dry run of an upgrade
python3 -m unittest discover -s tools/tests      # tool tests
```

Building the browser needs a Mac with about 100 GB free. See [docs/BUILDING.md](docs/BUILDING.md).

## Docs

- [ARCHITECTURE.md](docs/ARCHITECTURE.md): the layers and the rules for writing patches that survive upgrades
- [HIGH_SIERRA.md](docs/HIGH_SIERRA.md): what running on 10.13 takes, the plan and the risks
- [BUILDING.md](docs/BUILDING.md): fetch, patch and build on a Mac
- [MAINTAINING.md](docs/MAINTAINING.md): add or fix a patch, and handle an upgrade that conflicts
- [ROADMAP.md](docs/ROADMAP.md)

## Credits and license

Globenet is built on [Chromium](https://www.chromium.org/) by The Chromium Authors. The patch-series layout follows [ungoogled-chromium](https://github.com/ungoogled-software/ungoogled-chromium). [Chromium Legacy](https://github.com/blueboxd/chromium-legacy) by blueboxd showed that current Chromium can run on old macOS releases.

Globenet's own files are under the [BSD 3-Clause license](LICENSE), the same license as Chromium. Chromium and its third-party components keep their own licenses. "Chromium" and "Chrome" are trademarks of Google LLC; Globenet is not affiliated with or endorsed by Google.

Created in [T3 Code](https://t3.codes).
