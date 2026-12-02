# Maintaining the patch series

In a checkout prepared with `tools/globenet.py apply`, every patch is one git commit whose subject is `[globenet] <patch path>`. To change a patch, change its commit, then run `export` to write the commits back to `patches/`.

## Add a patch

```sh
cd ~/globenet-chromium/src            # or the DEPS repository the change belongs to
# edit files...
git commit -am "[globenet] globenet/legacy-mac/guard-foo.patch"
python3 /path/to/globenet/tools/globenet.py export --dir ~/globenet-chromium/src
```

`export` writes the new patch file and adds it to the end of `patches/series`. Open the new file and replace the `Subject: TODO` line with what the patch does and why. If a change touches `chromium/src` and also a DEPS repository such as `third_party/angle`, make one commit (and so one patch) in each repository.

## Change a patch

```sh
# edit files...
git commit -a --fixup=<sha of the patch's commit>
git rebase -i --autosquash <the commit just below the first [globenet] commit>
python3 /path/to/globenet/tools/globenet.py export --dir ~/globenet-chromium/src
```

Run `python3 tools/globenet.py check` before you push. CI runs the same check on every push.

## When the upstream job opens a conflict issue

The issue lists the patches that did not apply to the new Chromium version, and the files involved.

1. Update `chromium_version.txt` to the new version on a branch.
2. Fetch that version and apply the series (run `reset` first if the checkout still has the old series applied):
   ```sh
   python3 tools/globenet.py fetch --dir ~/globenet-chromium
   python3 tools/globenet.py apply --dir ~/globenet-chromium/src
   ```
3. `apply` uses `git apply --3way` and stops at the first patch it cannot apply, leaving conflict markers in the files. Fix them, stage them with `git add -u`, commit with the subject printed in the error message, and run `apply` again. It continues with the remaining patches.
4. Run `export`, then `check`, and open a pull request.

If a patch is reported as **obsolete**, upstream already contains the same change. Delete the patch file and remove its line from `patches/series`.

## Keeping patches small

The rules are in [ARCHITECTURE.md](ARCHITECTURE.md#rules-for-patches). Before writing a patch, check whether the change can be a GN arg in `flags.gn` or a new file in `overlay/` instead.
