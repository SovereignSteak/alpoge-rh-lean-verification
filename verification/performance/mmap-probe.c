#include <sys/mman.h>
#include <sys/stat.h>
#include <stdint.h>
#include <stdio.h>
#include <fcntl.h>
#include <unistd.h>
#include <errno.h>
#include <string.h>
int main(int argc,char **argv) {
  if(argc!=2)return 3;
  int fd=open(argv[1],O_RDONLY);struct stat s;uintptr_t base=0;
  if(fd<0||fstat(fd,&s)||pread(fd,&base,sizeof(base),80)!=sizeof(base))return 3;
  void *hint=(void*)base;
  void *a=mmap(hint,s.st_size,PROT_READ|PROT_WRITE,MAP_PRIVATE,fd,0);
  printf("file=%s bytes=%lld requested=%p hint_result=%p errno=%d\n",argv[1],(long long)s.st_size,hint,a,errno);
  if(a!=MAP_FAILED)munmap(a,s.st_size);
  errno=0;void *b=mmap(hint,s.st_size,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_FIXED|MAP_EXCL,fd,0);
  printf("exclusive_result=%p errno=%d\n",b,errno);
  if(b!=MAP_FAILED){
    unsigned char before=*(unsigned char*)b;errno=0;
    void *c=mmap(hint,s.st_size,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_FIXED|MAP_EXCL,fd,0);
    printf("collision_result=%p errno=%d preserved=%d\n",c,errno,*(unsigned char*)b==before);
    if(c!=MAP_FAILED)return 2;
    munmap(b,s.st_size);
  }
  close(fd);return 0;
}
