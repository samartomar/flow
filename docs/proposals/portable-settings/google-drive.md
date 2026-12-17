# Google Drive in Flow

Open **Settings → Account & data → Sign in with Google**. Sign in in the system browser.
Select categories, check the dictionary samples and choose **Sync Now**.
Review the local and remote copies, then approve. Check a differing value
to use Drive's version on both computers. Distinct dictionary entries combine.
Changing categories requires another preview.

After sign-in, open **Account & data → Your name** and select **Use Google name**
to fill the Home greeting from the connected account. Edit it or cancel
before saving. The greeting stays on this device, even after disconnect.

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

## Conflicts, resets and recovery

Independent edits merge on the next sync. When two devices change the same
value differently, review the alternatives in Manage. Leave a row unchecked
to keep the first value shown, or check one alternative per entry, then
approve. A reset can conflict with an edit. Device clocks never break ties.

Choose **Reset on this device** for preferences or entries that should stay
local until you select **Resume syncing values**. **Reset everywhere** uses
each device's defaults and removes the selected dictionary entries on the
next sync. Removing an entry in Dictate also removes it from the synced
dictionary. Drive retains deletion markers including the normalized entry
name so an offline computer cannot bring back a deleted entry. Omitting
an entry from a file does not request a shared deletion.

**Review copy** and **Previous settings** show changes from the same local
copy. Each successful import, sync apply or reset that changes values
replaces the previous copy for this account. Confirm to restore the listed
values here and turn off daily sync. Check the result before syncing again.
**Remove copy** deletes that local recovery copy. Disconnect keeps it for
this account. Signed-out imports have their own copy under **Previous settings**.
