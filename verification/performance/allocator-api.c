#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

__attribute__((weak)) void free_sized(void *p, size_t size) { (void)size; free(p); }

int main(void) {
    Dl_info info;
    if (dladdr(dlsym(RTLD_DEFAULT, "malloc"), &info))
        printf("malloc provider: %s\n", info.dli_fname);
    if (dladdr(dlsym(RTLD_DEFAULT, "free_sized"), &info))
        printf("free_sized provider: %s\n", info.dli_fname);
    fflush(stdout);
    void *p = malloc(48);
    if (!p) return 1;
    memset(p, 0x5a, 48);
    free_sized(p, 48);
    p = calloc(16, 8);
    if (!p) return 2;
    p = realloc(p, 256);
    if (!p) return 3;
    free(p);
    puts("allocator API control passed");
    return 0;
}
