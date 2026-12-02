# //globenet

This directory does not exist upstream. `tools/globenet.py apply` copies it
into the Chromium checkout as `src/globenet/`.

New Globenet code belongs here rather than inside a patch: a file Chromium
does not have can never conflict with a Chromium update. Patches should only
add the small hooks that make Chromium build or call what lives here.

Planned contents (see docs/HIGH_SIERRA.md):

- `compat/`: a static library of fallbacks for C functions and Objective-C
  methods that are missing on macOS 10.13, linked into the browser so that
  upstream code can keep calling the newer API.
