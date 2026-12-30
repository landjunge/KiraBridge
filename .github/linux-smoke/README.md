# Internal Linux x64 package

Use the manual **Private release candidate** workflow on the reviewed main commit.
Choose `linux-x64` for the server candidate. ARM requires its own selection
and approval. Linux runs on a standard GitHub-hosted Ubuntu 24.04 x64 VM.
Do not register a runner or connect a production Docker daemon.

1. Check main and its CI. Obtain approval for the full commit SHA. Record the
   previous value or absence of `KB_LINUX_CANDIDATE_SHA`, set it to the approved
   SHA and verify it independently. Do not change the ARM variable.
2. Generate an ephemeral RSA certificate locally. Supply **only the public
   certificate** as single-line base64 DER in `linux_recipient`. Keep the
   private key off GitHub. Launch one dispatch, record the run ID and verify
   the actual checkout. A skipped job is not package evidence.
3. The same server archive must pass both non-root container smokes.
   `sh scripts/ci_linux_release_smoke.sh dist/candidate` uses Ubuntu 24.04.
   Add `debian` for Debian 13. Both use digest-pinned images, a read-only
   filesystem, bounded temporary storage and separate proof files. They
   share the runner kernel. Neither tests native systemd activation.
4. Only the encrypted CMS envelope is uploaded, with one day of retention.
   Public workflow logs can show metadata and checksums. Compare the downloaded
   artifact digest and CMS SHA256 with the approved run. Decrypt into private
   temporary storage with OpenSSL 3 or newer. Check the exit status before
   opening the result. Inspect archive paths before extracting, check
   SHA256SUMS and the release manifest, then compare both smoke reports with
   the exact archive SHA256 and commit. Keep the candidate internal.
5. On completion or failure restore the previous approval only if the
   variable still contains this operation's SHA. Verify the resulting state.
   If main, the approval or the checkout changed, stop and reconcile.

Example local key preparation and decryption in a fresh private directory

```sh
umask 077
openssl req -x509 -newkey rsa:3072 -nodes -days 5 -subj /CN=internal-candidate \
  -outform DER -keyout recipient.key -out recipient.der
openssl base64 -A -in recipient.der -out public-input.txt
# After verifying the downloaded envelope
openssl cms -decrypt -binary -inform DER -in candidate.cms \
  -inkey recipient.key -out candidate.tar
```
