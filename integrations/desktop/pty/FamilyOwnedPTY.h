#ifndef KIRABRIDGE_FAMILY_OWNED_PTY_H
#define KIRABRIDGE_FAMILY_OWNED_PTY_H

#include <stdint.h>
#include <sys/types.h>

/* Internal Family host transport. One serialized owner, with no external PID or
 * terminal adoption and no competing waitpid caller. Functions return errno
 * values on failure. A nonnull envp supplies the child environment. A null
 * envp explicitly requests ordinary environment inheritance from the host. */
typedef struct FamilyOwnedPTY FamilyOwnedPTY;

/* launcher is the host's bundled FamilyPTYChild executable, never user input.
 * A successful start owns the launcher PID. Exit 126/127 reports failure to
 * set up the controlling terminal or exec the target, respectively. */
int family_pty_start(FamilyOwnedPTY **result, const char *launcher, const char *path,
                     char *const argv[],
                     char *const envp[], unsigned short cols, unsigned short rows);

/* The same transport with an explicit initial working directory. */
int family_pty_start_in_directory(FamilyOwnedPTY **result, const char *launcher,
                                  const char *path, char *const argv[],
                                  char *const envp[], const char *directory,
                                  unsigned short cols, unsigned short rows);

/* PID of the current, unreaped child. Zero after a confirmed exit. */
pid_t family_pty_pid(const FamilyOwnedPTY *session);

/* Kernel birth in microseconds, or zero without a live owned child. */
uint64_t family_pty_birth(const FamilyOwnedPTY *session);

/* Borrowed nonblocking master, valid until close. The owner detaches any I/O
 * sources before closing; consumers never close or duplicate this descriptor. */
int family_pty_master(const FamilyOwnedPTY *session);

int family_pty_resize(FamilyOwnedPTY *session, unsigned short cols, unsigned short rows);

/* Returns EAGAIN if the owned child still runs, or its cached wait status. */
int family_pty_poll_exit(FamilyOwnedPTY *session, int *status);

/* Close the master (TTY hangup), allow the child a bounded grace period, then
 * reap it. Only the exact unreaped child can receive a fallback signal.
 * Normally consumes and clears the handle. If sending the fallback fails, the
 * master stays closed and the handle remains available for reaping.
 * Call on the owner's worker, not the UI thread. */
int family_pty_close(FamilyOwnedPTY **session, int *status);

#endif
