#include "FamilyOwnedPTY.h"

#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <unistd.h>

static volatile sig_atomic_t resized;

static void resize_notice(int signal_number) {
    (void)signal_number;
    resized = 1;
}

static void hangup_notice(int signal_number) {
    (void)signal_number;
    _exit(42);
}

static int child(int unrelated_fd, int ignore_hangup) {
    assert(isatty(STDIN_FILENO) && isatty(STDOUT_FILENO) && isatty(STDERR_FILENO));
    assert(fcntl(unrelated_fd, F_GETFD) == -1 && errno == EBADF);
    assert(getenv("TERM") && strcmp(getenv("TERM"), "xterm-256color") == 0);
    int control = open("/dev/tty", O_RDONLY);
    assert(control >= 0);
    assert(getsid(0) == getpid() && tcgetpgrp(control) == getpgrp());
    close(control);

    struct winsize size;
    assert(ioctl(STDIN_FILENO, TIOCGWINSZ, &size) == 0);
    assert(size.ws_col == 80 && size.ws_row == 24);
    assert(signal(SIGWINCH, resize_notice) != SIG_ERR);
    assert(signal(SIGHUP, ignore_hangup ? SIG_IGN : hangup_notice) != SIG_ERR);
    printf("ready: Grüße\n");
    fflush(stdout);

    if (ignore_hangup) {
        for (;;) {
            pause();
        }
    }

    char line[80];
    assert(fgets(line, sizeof(line), stdin) != NULL && strcmp(line, "Über\n") == 0);
    fprintf(stderr, "stdin matched\n");
    assert(resized && ioctl(STDIN_FILENO, TIOCGWINSZ, &size) == 0);
    assert(size.ws_col == 100 && size.ws_row == 33);
    printf("resized: 100x33\n");
    fflush(stdout);
    for (;;) {
        pause();
    }
}

static void receive(int fd, const char *expected) {
    char text[1024] = {0};
    size_t used = 0;
    for (int attempt = 0; attempt < 30 && strstr(text, expected) == NULL; ++attempt) {
        struct pollfd source = {.fd = fd, .events = POLLIN};
        if (poll(&source, 1, 100) <= 0) {
            continue;
        }
        ssize_t count = read(fd, text + used, sizeof(text) - used - 1);
        if (count < 0 && (errno == EAGAIN || errno == EINTR)) {
            continue;
        }
        if (count <= 0) {
            break;
        }
        used += (size_t)count;
    }
    if (!strstr(text, expected)) {
        fprintf(stderr, "expected %s, received %s\n", expected, text);
        abort();
    }
}

int main(int argc, char **argv) {
    if (argc == 3) {
        return child(atoi(argv[1]), strcmp(argv[2], "fallback") == 0);
    }
    assert(argc == 2 && argv[0][0] == '/' && argv[1][0] == '/');
    int sentinel = fcntl(STDERR_FILENO, F_DUPFD, 20);
    assert(sentinel >= 0 && fcntl(sentinel, F_GETFD) == 0);
    char sentinel_text[32];
    snprintf(sentinel_text, sizeof(sentinel_text), "%d", sentinel);
    char *env[] = {"TERM=xterm-256color", NULL};
    char *graceful[] = {argv[0], sentinel_text, "graceful", NULL};
    char *fallback[] = {argv[0], sentinel_text, "fallback", NULL};
    FamilyOwnedPTY *first = NULL, *second = NULL;
    assert(family_pty_start(&first, "/nonexistent/family-pty-launcher", argv[0], graceful, env, 80, 24)
           == ENOENT && first == NULL);
    assert(family_pty_start(&first, argv[1], argv[0], graceful, env, 80, 24) == 0);
    assert(family_pty_start(&second, argv[1], argv[0], fallback, env, 80, 24) == 0);
    close(sentinel);

    int master = family_pty_master(first), status = 0;
    assert(fcntl(master, F_GETFD) & FD_CLOEXEC);
    assert(fcntl(master, F_GETFL) & O_NONBLOCK);
    receive(master, "ready: Grüße");
    receive(family_pty_master(second), "ready: Grüße");
    assert(family_pty_poll_exit(first, &status) == EAGAIN);
    assert(family_pty_resize(first, 0, 33) == EINVAL);
    assert(family_pty_resize(first, 100, 33) == 0);
    const char input[] = "Über\n";
    assert(write(master, input, sizeof(input) - 1) == (ssize_t)(sizeof(input) - 1));
    receive(master, "Über\r\nstdin matched\r\nresized: 100x33");
    assert(family_pty_close(&first, &status) == 0 && first == NULL);
    assert(WIFEXITED(status) && WEXITSTATUS(status) == 42);
    assert(fcntl(master, F_GETFD) == -1 && errno == EBADF);

    // Closing one handle must not hang up or reap the other synthetic session.
    assert(family_pty_poll_exit(second, &status) == EAGAIN);
    assert(family_pty_close(&second, &status) == 0 && second == NULL);
    assert(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
    assert(waitpid(-1, &status, WNOHANG) == -1 && errno == ECHILD);
    puts("Darwin owned PTY: controlling tty, UTF-8/echo, SIGWINCH, hangup, exact-child fallback, reaped");
}
