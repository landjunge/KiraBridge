#include "FamilyOwnedPTY.h"

#include <errno.h>
#include <fcntl.h>
#include <libproc.h>
#include <sys/proc.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;

struct FamilyOwnedPTY {
    int master;
    pid_t child;
    int wait_status;
};

static int set_size(int fd, unsigned short cols, unsigned short rows) {
    if (cols == 0 || rows == 0) {
        return EINVAL;
    }
    const struct winsize size = {.ws_row = rows, .ws_col = cols};
    return ioctl(fd, TIOCSWINSZ, &size) == 0 ? 0 : errno;
}

static int spawn_on_slave(pid_t *child, const char *slave, const char *launcher,
                          char *const argv[], char *const envp[]) {
    posix_spawn_file_actions_t actions;
    int error = posix_spawn_file_actions_init(&actions);
    if (error != 0) {
        return error;
    }
    // Launch in a fresh session. The launcher makes the slave controlling.
    // CLOEXEC_DEFAULT keeps unrelated host descriptors out of the child.
    error = posix_spawn_file_actions_addopen(&actions, STDIN_FILENO, slave, O_RDWR, 0);
    if (error == 0) {
        error = posix_spawn_file_actions_adddup2(&actions, STDIN_FILENO, STDOUT_FILENO);
    }
    if (error == 0) {
        error = posix_spawn_file_actions_adddup2(&actions, STDIN_FILENO, STDERR_FILENO);
    }

    posix_spawnattr_t attributes;
    if (error == 0) {
        error = posix_spawnattr_init(&attributes);
        if (error == 0) {
            sigset_t mask, defaults;
            sigemptyset(&mask);
            sigfillset(&defaults);
            sigdelset(&defaults, SIGKILL);
            sigdelset(&defaults, SIGSTOP);
            error = posix_spawnattr_setsigmask(&attributes, &mask);
            if (error == 0) {
                error = posix_spawnattr_setsigdefault(&attributes, &defaults);
            }
            if (error == 0) {
                error = posix_spawnattr_setflags(&attributes, POSIX_SPAWN_SETSID |
                    POSIX_SPAWN_CLOEXEC_DEFAULT | POSIX_SPAWN_SETSIGDEF | POSIX_SPAWN_SETSIGMASK);
            }
            if (error == 0) {
                error = posix_spawn(child, launcher, &actions, &attributes, argv, envp);
            }
            posix_spawnattr_destroy(&attributes);
        }
    }
    posix_spawn_file_actions_destroy(&actions);
    return error;
}

int family_pty_start(FamilyOwnedPTY **result, const char *launcher, const char *path,
                     char *const argv[], char *const envp[], unsigned short cols, unsigned short rows) {
    return family_pty_start_in_directory(result, launcher, path, argv, envp, NULL, cols, rows);
}

int family_pty_start_in_directory(FamilyOwnedPTY **result, const char *launcher,
                                  const char *path, char *const argv[],
                                  char *const envp[], const char *directory,
                                  unsigned short cols, unsigned short rows) {
    if (result == NULL || *result != NULL || launcher == NULL || launcher[0] != '/' ||
        path == NULL || path[0] != '/' ||
        argv == NULL || argv[0] == NULL || cols == 0 || rows == 0 ||
        (directory != NULL && directory[0] != '/')) {
        return EINVAL;
    }
    size_t count = 0;
    while (argv[count] != NULL) {
        ++count;
    }
    FamilyOwnedPTY *session = calloc(1, sizeof(*session));
    const char **launch_args = calloc(count + 6, sizeof(*launch_args));
    if (session == NULL || launch_args == NULL) {
        free(session);
        free(launch_args);
        return ENOMEM;
    }
    char col_arg[6], row_arg[6];
    snprintf(col_arg, sizeof(col_arg), "%hu", cols);
    snprintf(row_arg, sizeof(row_arg), "%hu", rows);
    launch_args[0] = launcher;
    launch_args[1] = col_arg;
    launch_args[2] = row_arg;
    launch_args[3] = directory != NULL ? directory : "";
    launch_args[4] = path;
    for (size_t index = 0; index < count; ++index) {
        launch_args[index + 5] = argv[index];
    }
    int master = posix_openpt(O_RDWR | O_NOCTTY | O_CLOEXEC | O_NONBLOCK);
    if (master < 0) {
        int error = errno;
        free(launch_args);
        free(session);
        return error;
    }
    // TIOCPTYGNAME is Darwin's ptsname operation with caller-owned storage.
    char slave[128];
    int error = 0;
    if (grantpt(master) != 0 || unlockpt(master) != 0 ||
        ioctl(master, TIOCPTYGNAME, slave) != 0) {
        error = errno;
    }
    if (error == 0) {
        error = spawn_on_slave(&session->child, slave, launcher, (char *const *)launch_args,
                               envp != NULL ? envp : environ);
    }
    free(launch_args);
    if (error != 0) {
        close(master);
        free(session);
        return error;
    }
    session->master = master;
    *result = session;
    return 0;
}

pid_t family_pty_pid(const FamilyOwnedPTY *session) {
    return session->child;
}

uint64_t family_pty_birth(const FamilyOwnedPTY *session) {
    pid_t pid = family_pty_pid(session);
    struct proc_bsdinfo info;
    int size = (int)sizeof(info);
    if (pid <= 1 || proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, size) != size ||
        info.pbi_pid != (uint32_t)pid || info.pbi_ppid != (uint32_t)getpid() ||
        info.pbi_uid != getuid() || info.pbi_status == SZOMB || !info.pbi_start_tvsec) {
        return 0;
    }
    return info.pbi_start_tvsec * 1000000ULL + info.pbi_start_tvusec;
}

int family_pty_master(const FamilyOwnedPTY *session) {
    return session->master;
}

int family_pty_resize(FamilyOwnedPTY *session, unsigned short cols, unsigned short rows) {
    return set_size(session->master, cols, rows);
}

static int wait_for_child(FamilyOwnedPTY *session, int options) {
    if (session->child == 0) {
        return 0;
    }
    pid_t exited;
    do {
        exited = waitpid(session->child, &session->wait_status, options);
    } while (exited < 0 && errno == EINTR);

    if (exited < 0) {
        return errno;
    }
    if (exited == 0) {
        return EAGAIN;
    }
    session->child = 0;
    return 0;
}

int family_pty_poll_exit(FamilyOwnedPTY *session, int *status) {
    int error = wait_for_child(session, WNOHANG);
    if (error == 0 && status != NULL) {
        *status = session->wait_status;
    }
    return error;
}

int family_pty_close(FamilyOwnedPTY **handle, int *status) {
    if (handle == NULL || *handle == NULL) {
        return EINVAL;
    }
    FamilyOwnedPTY *session = *handle;
    if (session->master >= 0) {
        close(session->master);
        session->master = -1;
    }

    int error = wait_for_child(session, WNOHANG);
    const struct timespec interval = {.tv_nsec = 10000000};
    for (int attempt = 0; error == EAGAIN && attempt < 25; ++attempt) {
        nanosleep(&interval, NULL);
        error = wait_for_child(session, WNOHANG);
    }
    // EAGAIN proves this PID is still our child and has not been reaped. This
    // owner is the only waiter. No arbitrary PID or group is ever signaled.
    if (error == EAGAIN) {
        if (kill(session->child, SIGKILL) == 0 || errno == ESRCH) {
            error = wait_for_child(session, 0);
        } else {
            // Keep the ownership record so the caller can still reap the child.
            return errno;
        }
    }
    if (error == 0 && status != NULL) {
        *status = session->wait_status;
    }
    *handle = NULL;
    free(session);
    return error;
}
