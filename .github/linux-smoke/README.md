# Linux package smoke on an isolated Debian runner

`sh scripts/ci_linux_release_smoke.sh dist/candidate` runs the packaged installer
and smoke check as the non-root runner UID inside digest-pinned official Ubuntu
24.04 **userspace**, sharing the Debian host kernel. This establishes neither
native Ubuntu-kernel nor macOS/launchd acceptance. The installer's Ubuntu guard
remains intact; Debian installation support is not claimed.

Docker must already be available to the runner. Only the image build installs
packages; the host receives no apt/sudo changes. The container has a read-only
filesystem, a read-only smoke script and candidate mount, a bounded executable
temporary filesystem and a separate private evidence output directory. No host
Docker socket, credentials, host networking or privileged mode is passed inside.
Pinned installer downloads use Docker's normal bridge network.

The helper removes its exact labelled container/image and propagates failures.
It retains diagnostics and fails if cleanup cannot be confirmed. Docker's normal
shared build cache and the official base image are not globally pruned. Only
successful `smoke-Linux-x86_64.json` and separate container-environment evidence are copied into the candidate output,
including the observed userspace, non-root UID, architecture and base-image pin.
The macOS workflow still runs its smoke check natively.

## One approved Linux job

Workflow 388408753 (`release-candidate.yml`) requires one target. Select
`linux-x64` for the server candidate. The independent ARM job runs only for
`arm64`. No push or pull request schedules either job. A skipped Linux job
is **never** package evidence, even if the workflow is green.

### Before dispatch

1. Review the merged main commit and its CI, workflow, composite action,
   dependencies, installer and smoke scripts. Obtain separate authorization
   for the exact main SHA, one manual dispatch, one ephemeral registration
   and the public-repository artifact with 14-day retention. Check the
   original value or absence of `KB_LINUX_CANDIDATE_SHA`. Set it only to
   the approved full lowercase SHA and verify it independently. Do not set
   the ARM variable for this operation.
2. Prepare a clean, disposable Debian 13 x86-64 VM with a non-root account,
   Git, Bash, Python 3, findmnt, disk-backed temporary storage and its own
   Docker engine. Allow space for the smoke container's 3 GiB memory limit.
   No production account, persistent runner, host socket, mounted home,
   shared cache, cloud metadata, internal service access or inherited secrets.
   The Docker daemon belongs to the disposable VM. Do not extend existing
   runner permissions. If isolation is unavailable, stop before dispatch.
3. Obtain the [Linux x64 runner archive](https://github.com/actions/runner/releases/tag/v2.339.1).
   Check that this reviewed version is still supported. Re-review the pin
   before changing it. Verify the archive without extracting or running it.

   ```sh
   python3.11 -IB scripts/plan_linux_candidate.py actions-runner-linux-x64-2.339.1.tar.gz
   ```

### Bind the registration to the pending job

1. Dispatch once at the approved main SHA with `target=linux-x64` and record
   the run ID. Reconcile any ambiguous result before further action. Save
   fresh REST responses from the trusted control plane for
   `GET /repos/landjunge/KiraBridge/actions/runs/{id}` and
   `GET /repos/landjunge/KiraBridge/actions/runs/{id}/attempts/1/jobs`.
   Confirm the actor and input against the authorized dispatch. Independently
   refresh main, the approval and the absence of competing jobs for the label.
   Supply the unmodified JSON privately to the offline planner.

   ```sh
   python3.11 -IB scripts/plan_linux_candidate.py actions-runner-linux-x64-2.339.1.tar.gz \
     --approved "$APPROVED" --main "$CURRENT_MAIN" --actor "$AUTHORIZED_LOGIN" --run-id "$RUN_ID" \
     --run run.json --jobs jobs.json
   ```

2. Only after a successful match, use a short-lived repository registration
   credential through the protected provisioning channel. Never store it in
   the plan, command history, logs or workspace. Register for this repository
   only with the exact returned name and single label, `--ephemeral`,
   `--no-default-labels`, `--disableupdate`. No service, replacement, default
   labels or reusable credentials. Recheck the assignment before starting
   the listener. The runner must be named `kb-linux-<run-id>-1` with label
   `kirabridge-linux-smoke-<run-id>-1`. No generic runner can match by default.
   Labels route jobs and cannot authenticate them. The planner checks a
   snapshot and cannot reserve a job. Keep the VM disposable and isolated
   even after the check. See [GitHub runner security](https://docs.github.com/en/actions/reference/security/secure-use#hardening-for-self-hosted-runners).
3. Confirm the actual run, job ID, SHA and runner identity. Require successful
   source, family pin, build and container smoke steps, archive checksum,
   container evidence and artifact digest. Check normalized reporting
   separately. Do not publish a release or install the package.
4. On completion, failure or cancellation, verify deregistration by runner
   ID. If the job never landed, remove only the owned registration under
   the approved cleanup scope. Destroy the VM and check that no runner
   remains. Restore the former SHA variable only if it still has this
   operation's value, deleting it if previously absent. Read it back.
   On drift, stop and report. Never rerun or silently fall back to another
   runner.
