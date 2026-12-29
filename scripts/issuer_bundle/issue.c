/* One command only. No shell, user-controlled loader settings or arbitrary runtime path. */
#include <unistd.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/resource.h>
#include <fcntl.h>
#define ROOT "/Library/PrivilegedHelperTools/com.kirabridge.issuer"
#define OP ROOT "/runtime/operator"

int main(int argc, char **argv) {
    const char alnum[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
    const char valid[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-";
    struct stat s;
    if (geteuid() != 0 || argc != 4 || strcmp(argv[1], "issue") || strcmp(argv[2], "kiros")
        || !argv[3][0] || !strchr(alnum, argv[3][0]) || strlen(argv[3]) > 128
        || strspn(argv[3], valid) != strlen(argv[3]) || fstat(1, &s) || !S_ISFIFO(s.st_mode))
        return 64;
    const char *paths[] = {"/Library", "/Library/PrivilegedHelperTools", ROOT, ROOT "/runtime",
                           ROOT "/runtime/_internal", OP};
    for (size_t i = 0; i < sizeof(paths) / sizeof(paths[0]); ++i) {
        if (lstat(paths[i], &s) || s.st_uid || (s.st_mode & 0022)
            || (i == 5 ? !S_ISREG(s.st_mode) : !S_ISDIR(s.st_mode)))
            return 77;
    }
    const struct rlimit zero = {0, 0};
    if (setrlimit(RLIMIT_CORE, &zero) || chdir("/")) return 77;
    umask(0077);
    int fd = open("/dev/null", O_RDWR);
    if (fd < 0 || dup2(fd, 0) < 0 || dup2(fd, 2) < 0) return 77;
    if (fd > 2) close(fd);
    char *env[] = {"PATH=/usr/bin:/bin", "HOME=/var/root", "LANG=en_US.UTF-8",
                   "OPENSSL_CONF=/dev/null", "OPENSSL_MODULES=/var/empty", NULL};
    char *args[] = {OP, "issue", "kiros", argv[3], NULL};
    execve(OP, args, env);
    return 77;
}
