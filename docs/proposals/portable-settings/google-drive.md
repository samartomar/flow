# Google Drive in Flow

Open **Settings → Your data → Google Drive**. Sign in in the system browser.
Select categories, check the dictionary samples and choose **Sync Now**.
Review the local and remote copies, then approve. Check a differing value
to use Drive's version on both computers. Distinct dictionary entries combine.
Changing categories requires another preview.

Daily sync starts off. Enable it after approval to attempt sync every 24 hours
while Flow runs. One overdue attempt runs at launch or after wake. A successful
manual sync restarts the interval. Open Manage for pending edits, last success
and errors. After an expired grant, disconnect and sign in again.

Disconnect cancels pending work and removes the saved sign-in. An upload
already sent may complete. Local settings, per-account comparison data in
`~/.flow/sync` and the Drive copy remain. Disconnect before switching accounts.
Google account permissions can also be revoked in your Google Account.

## Configure a desktop build

1. Enable Drive API in one Google Cloud project. Configure the OAuth consent
   screen and test users. Request only
   [Drive app data](https://developers.google.com/workspace/drive/api/guides/appdata).
2. Create a [Desktop app client](https://developers.google.com/identity/protocols/oauth2/native-app).
   Use the same downloaded JSON for both platforms. Keep its `installed`
   object including `client_id` and `client_secret`. Desktop client metadata
   is distributable and cannot be treated as confidential. Never include
   user grants or tokens in this file.
3. Save it outside the repository as `~/.flow/google-desktop.json` for a
   local checkout or a Mac launcher. For a Windows package, set
   `FLOW_GOOGLE_DESKTOP_FILE` to the absolute path of that file during
   the PyInstaller build. A file beside the profile overrides bundled
   metadata. Restart Flow. Missing configuration leaves offline transfer available.

## Native release gate

Use disposable profiles and a test Google account on both OSes. In each
installed build decline, cancel, then accept consent and verify the browser
returns to Flow. Confirm that the first approval on one device appears on
the other. Restart both, verify refresh after expiry and disconnect. Check
Keychain or Credential Manager for creation and removal. Deny access and
verify the error leaves dictation usable. Confirm logs and profiles contain
no tokens. Test a second account and verify a new preview and daily sync off.

For an isolated native vault check, set `FLOW_TEST_NATIVE_VAULT=yes` and run
`python -m unittest discover -s tests -p test_google_sync.py`. This creates,
updates and removes a temporary credential. The default suite uses simulated
accounts and credential storage.
