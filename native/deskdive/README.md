# Enhanced DeskDive for macOS

Flow launches a separate executable. The [patch](macos.patch) preserves the native changes through Phase 14 against [DeskDive v0.4.0](https://github.com/lymvista/DeskDive/tree/7b64b1cfecfab1099b7c26b4c460e9f05c746307) under the included [MIT license](LICENSE-MIT). It covers microphone changes, local speech, Talkback acknowledgements, Accessibility targeting, verified edits and scoped background work. No Rust dependencies are added. Flow Settings installs the stock release separately.

## Verify the source on an Apple silicon Mac

From the Flow checkout with Rust and Xcode command line tools installed, use a new working directory.

```sh
patch_file="$PWD/native/deskdive/macos.patch"
work=$(mktemp -d)
git clone --branch v0.4.0 --depth 1 https://github.com/lymvista/DeskDive.git "$work/deskdive"
cd "$work/deskdive" || exit 1
test "$(git rev-parse HEAD)" = 7b64b1cfecfab1099b7c26b4c460e9f05c746307 || exit 1
git apply --index "$patch_file" || exit 1
test "$(git write-tree)" = 1bd28ed9ee39a249a74731195a95293dfc45bac5 || exit 1
export CARGO_PROFILE_RELEASE_LTO=false CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
cargo test --release --locked --lib --bin deskdive --test native_macos_suite \
  --test talkback_suite --test control_suite --test models_brain_suite \
  --test issue12_speech_vad_suite --test cli_suite
cargo clippy --release --locked --lib --bin deskdive -- -D warnings
cargo build --locked --release
shasum -a 256 target/release/deskdive
```

The tree hash verifies source identity. Toolchain and build paths can change the executable hash. Test in isolation before approving a new digest in Flow. Keep the previous binary for rollback. The stock installer cannot overwrite an enhanced build.

## Upstream updates

1. Verify the tag commit, release archive against SHA256SUMS, executable digest, MCP tool schemas and observation formats. Keep old digests mapped to their original versions. Select Talkback support by verified build.
2. Apply the patch in a clean checkout. Review conflicts, dependencies and automatically merged code, especially microphone lifecycle, cancellation and local confirmations. Keep upstream and enhanced releases independent. Track the [0.4.1 port](https://github.com/samartomar/flow/issues/110).
3. Repeat native and Flow tests, then [voice qualification](https://github.com/samartomar/flow/issues/109). Check the foreground app and pointer during scoped edits. Escape and input on a bound window must interrupt. Unrelated work in another window can continue while both bound windows remain inactive.
4. Refresh the base, patch, tree hash and tested build digest together. Verify a fresh installation, upgrade and rollback before retiring a previous build.
