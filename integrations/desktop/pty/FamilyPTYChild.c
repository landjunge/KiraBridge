#include <limits.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <unistd.h>

extern char **environ;

static unsigned short dimension(const char *text) {
    char *end;
    unsigned long value = strtoul(text, &end, 10);
    return end != text && *end == '\0' && value <= USHRT_MAX ? (unsigned short)value : 0;
}

int main(int argc, char **argv) {
    if (argc < 6 || argv[4][0] != '/' || getsid(0) != getpid() || !isatty(STDIN_FILENO)) {
        return 126;
    }
    const struct winsize size = {.ws_col = dimension(argv[1]), .ws_row = dimension(argv[2])};
    if ((argv[3][0] != '\0' && chdir(argv[3]) != 0) || size.ws_col == 0 || size.ws_row == 0 || ioctl(STDIN_FILENO, TIOCSCTTY, 0) != 0 ||
        ioctl(STDIN_FILENO, TIOCSWINSZ, &size) != 0 ||
        setenv("TERM", "xterm-256color", 1) != 0) {
        return 126;
    }
    execve(argv[4], &argv[5], environ);
    return 127;
}
