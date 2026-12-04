---
name: lyrion-release
description: Versioning and packaging rules for the Lyrion and Music Assistant Kodi add-ons. Use when making a change to this repo, bumping add-on versions, building test ZIPs, committing, pushing, or publishing a GitHub release.
---

# Kodi add-on versioning and packaging

The repo holds three add-ons:
- `script.lyrion.common`: shared now-playing screen (library add-on)
- `plugin.audio.lyrion`: Lyrion player
- `plugin.audio.musicassistant`: Music Assistant player

## Every small change

1. Bump the patch number (`x.x.n` to `x.x.n+1`) in the `addon.xml` of each add-on that changed. Do not skip numbers or reuse a version. If a change touches the shared library, bump `script.lyrion.common` and both plugins so their dependency versions match.
2. Build one test ZIP per changed add-on into the repo root, named `<addon-id>-<version>-kodi21.zip`, from the working tree:
   - Take the files from `git ls-files -c -o --exclude-standard -- <addon-dir>`, copying each into a temp directory under `<addon-id>/`.
   - Zip that directory so the archive's top folder is the add-on id.
   - Do not include `.git`, existing ZIPs, `kodi.log`, `__pycache__`, `.DS_Store`, or unrelated untracked files in the repo root (for example images the user keeps there).
3. Verify each ZIP's `addon.xml` version and list its contents to confirm nothing unrelated is inside.
4. Leave the change uncommitted. Do not commit, push, tag, or publish.

The ZIP files are gitignored by `*-kodi21.zip`. Keep old ZIPs in the repo root; do not delete them.

## Commit, push, and release (only when the user asks)

Only do this when the user explicitly says to commit, push, or release. Small changes accumulate until the user decides a release is warranted.

1. Commit only the changed files by name. Use a message that explains why. End it with the attribution line from the current session instructions (for example `Co-Authored-By: Claude Haiku 5.5 <noreply@anthropic.com>`).
2. Push `main`.
3. Build each release ZIP from the commit with `git archive --format=zip --prefix=<addon-id>/ -o <out> <commit> -- <addon-dir>`.
4. Create tag `v<version>` and a GitHub release named `<version>` with `gh release create`, attaching all the ZIPs. Pass `--target <commit>` with the full commit hash.
5. Use this release body:

```
### Changes
- <one bullet per user-visible change>

Install `script.lyrion.common` first, then the ZIP for each add-on you use.
```

6. Verify with `gh release view v<version>` that the asset names and tag are correct.

## Kodi-side issues

- The `kodi.log` in the repo root is stale. Do not diagnose from it.
- When an issue depends on how Kodi behaves (texture loading, skin rendering, timing), ask the user for a fresh `kodi.log` from a run that reproduces the problem. Kodi does not log texture load timing, so a log may not explain visual timing issues on its own.

## Notes

- Do not rewrite history or force-push. Revert with a new commit if a commit needs to come out.
- Never store credentials in the repo or in scratch files. Use them only in the session.
