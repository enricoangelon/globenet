# Architecture: a patch set that keeps up with Chromium

The aim is to follow every Chromium release and spend as little time as possible fixing our own changes. Two things decide that time: **how much of our change can collide with upstream edits**, and **how soon we find out when it does**.

## Layers, from no conflicts to some

Put each change in the lowest layer that can hold it.

| Layer | Where | Can it conflict with upstream? |
|---|---|---|
| 0. Build args | `flags.gn` | No. GN args are a stable interface. |
| 1. New files | `overlay/` | No. Upstream does not have these files. `check` fails if upstream ever adds a file at the same path. |
| 2. Hooks | `patches/globenet/hooks/` | Rarely. These are one- to three-line edits that make Chromium build or call code in `overlay/`. |
| 3. Changes to upstream code | `patches/globenet/<area>/` | Sometimes. Keep them small, one concern each. |

Two examples:

- **The 10.13 target is layer 0.** `mac_deployment_target` and `mac_min_system_version` are GN args (`declare_args()` in `build/config/mac/mac_sdk.gni`), so lowering them needs no patch.
- **API fallbacks belong in layer 1.** If a missing macOS API can be given a fallback in our own library under `overlay/globenet/compat/`, the many upstream files that call it stay untouched. Only the one hook that links the library in is a patch.

## Rules for patches

1. **One concern per patch.** If a patch conflicts, only that concern has to be redone. A patch named `legacy-mac/guard-screen-capture-kit.patch` is easy to reason about; `legacy-mac/fixes.patch` is not.
2. **One repository per patch.** A patch touches either `chromium/src` or a single DEPS repository (V8, Skia, ANGLE...). The tool enforces this, because those repositories are versioned separately.
3. **Small hunks, away from busy lines.** Add code instead of rewriting it. Append to the end of a block instead of the middle of a list that upstream keeps editing. Keep upstream code in place and add an early return or a guard instead of deleting lines.
4. **Keep upstream identifiers alive.** If removing code would leave an upstream constant or function unused, keep a reference to it (see `legacy-mac/no-obsolete-os-warning.patch`). Otherwise `-Wunused-*` breaks the build and the hunk has to cover lines that upstream changes often.
5. **Never overwrite files from `overlay/`.** The overlay may only add files. Overwriting would silently drop upstream's changes to that file; a patch shows them as a conflict.
6. **Every patch starts with a description.** It says what the patch changes and why, in plain text before the first `diff --git`. When a patch conflicts two years from now, that text is how someone decides what to do.
7. **No renames, no quoted paths.** Patches are written with `--no-renames`, which `tools/globenet.py export` does for you.

## What happens on each Chromium release

```
new Chromium Stable ──► upstream.yml (daily, Ubuntu, a few minutes)
                          │  downloads only the files the patches touch,
                          │  at the old and the new version
                          │  applies the series to the old files (one commit each)
                          │  cherry-picks each commit onto the new files (3-way merge)
                          ▼
           ┌──────────────┴──────────────┐
     all patches apply             any conflict / obsolete patch
           │                               │
   PR: bump chromium_version.txt    issue: which patch, which files
   + refreshed patches                     │
           │                        a person fixes it in a checkout
   macOS build (build-macos.yml)   (docs/MAINTAINING.md)
```

A 3-way merge resolves far more than `patch` with fuzz. Moved code, edits in the lines around a hunk and unrelated edits in the same file all merge without help. A conflict is only reported when upstream changed the same lines a patch changes, or deleted the file. If upstream has made exactly the change a patch makes, the patch is reported as **obsolete** and can be dropped.

A patch that applies cleanly can still fail to compile or behave differently, for example when upstream renames a function the patch calls. The automatic check only covers whether patches apply. The macOS build covers whether they still work.

## Choosing the release channel

`upstream.yml` follows Chromium **Stable** unless the repository variable `CHROMIUM_CHANNEL` is set. Setting it to `extended` follows Extended Stable instead: a new major version every 8 weeks instead of every 4, with security fixes in between. That halves the number of major upgrades, which suits a small team.

## Why not a git fork of Chromium?

A fork with our commits on a Chromium branch (the Chromium Legacy model) needs a merge of millions of lines for every release, and the history mixes our changes into upstream's. A patch series keeps all of our work in a few dozen readable files, makes "what does Globenet change?" a question with a short answer, and lets anyone rebuild any release from a version number plus this repository.
