# Maintaining DeskDive for macOS

Flow launches a separately installed executable. The [release table](../../flow/desktop_versions.py) pins each stock Apple silicon archive, executable and MCP observation format. The [installer](../../flow/desktop_release.py) selects native extensions by executable digest. A new tag never grants compatibility.

| Stock release | Flow wrapper | Native extensions |
| --- | --- | --- |
| 0.3.0 | Original MCP observation format | Stock only |
| 0.4.0 | ROI and JPEG observations | [Current patch](macos.patch) |
| 0.4.1 | ROI and JPEG observations, default stock install | [Candidate patch](macos-0.4.1.patch), [partial live qualification](../../docs/testing/freefall-splash.md#enhanced-041-candidate--109-and-110) |

The two patches are independent deltas against their matching upstream tags, distributed under the [MIT license](LICENSE-MIT). Each includes microphone switching, Talkback acknowledgements, Accessibility targeting, verified edits and scoped background work. Neither changes upstream Cargo manifests or lockfiles. A stock binary cannot acquire these features from a version string.

## Reproduce a reviewed source tree

Run from Flow on an Apple silicon Mac with Git, Rust, Xcode command line tools and Flow's Python environment. Choose a fresh path for every run.

```sh
work=$(mktemp -d)
.venv/bin/python native/deskdive/port.py 0.4.1 "$work/candidate" --verify
```

The tool fetches the matching tag, checks the base commit, applies its patch and verifies the complete Git tree. Omit `--verify` to stop there. Verification runs the native suites (including recording for 0.4.1), Clippy, a locked release build and Flow's MCP handshake. It prints the candidate path and digest. It never installs a binary or edits preferences. The tree is reproducible. Compiler, target and build paths can affect the executable digest.

## Trial a new release

```sh
# Replay the known seven-file conflict case. Substitute the new tag for the next port.
.venv/bin/python native/deskdive/port.py 0.4.0 "$work/trial" --onto 0.4.1
```

This mode reports upstream manifest and lockfile changes, then attempts a three-way application in the new checkout. Conflicts leave a nonzero exit and a working tree for review. Even a clean merge runs no candidate code. Review new dependencies, build scripts and automatically merged paths. The 0.4.1 capture API changed even though Git merged the capture file cleanly.

1. Resolve conflicts in the trial checkout and stage the intended sources and tests. Check `git diff --cached --check`, `git diff --cached --stat` and the actual diff. Keep upstream dependency changes separate from the patch.
2. From Flow, save a fresh patch with `git -C "$work/trial" diff --cached --binary --full-index HEAD | sed 's/^ $//' > native/deskdive/macos-VERSION.patch`. Add the reviewed tag commit and `git -C "$work/trial" write-tree` to `PATCHES` in [port.py](port.py). Keep prior patches intact.
3. For stock support, compare the Apple silicon archive with the official release digest and SHA256SUMS. Verify the executable and review the MCP schemas and image formats before adding an explicit release entry. Test the wrapper, stock upgrade and rollback. Changing the default is a separate choice.
4. Reconstruct the new patch with `--verify`. Check live speech, playback interruption, a scoped edit, focus, the pointer and physical takeover. Track [voice qualification](https://github.com/samartomar/flow/issues/109) and [0.4.1 promotion](https://github.com/samartomar/flow/issues/110) separately. Add only the qualified executable digest to the correct capability table. Keep a verified previous executable and its matching approval for rollback.
5. Remove the temporary checkout and build products when finished. Flow Settings never builds source or replaces an enhanced installation with stock.

## Qualify an enhanced candidate before promotion

Use a separate macOS test account with its own Flow checkout, preferences and signed launcher. Leave the regular account’s executable, launcher configuration and preferences untouched.

1. In the test checkout, run the verification command above. Verify the printed SHA-256 against the candidate file. In that checkout only, add that digest and version to `TALKBACK_BUILDS` in `flow/desktop_release.py`. This registers the exact candidate for both connection and playback acknowledgements. Keep this temporary edit out of the PR.
2. Build the signed launcher in that account with `.venv/bin/python scripts/build_mac_app.py --open`. In Flow Settings use **Locate…** and **Connect DeskDive** to select the verified candidate by its absolute path. Configure Splash, Parakeet and Talkback in the test account. Confirm the enhanced version appears and the signed app uses the test checkout.
3. Run the third-pill checks in #109 and #110. Record the exact digest, results and failures. Quit the test session, remove the temporary approval and disconnect the test copy. Only propose the exact tested digest for production after qualification. Rebuilt executables with different hashes need their own verification.
