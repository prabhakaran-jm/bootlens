/* Test-only synthetic children, never included in a boot image. */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <signal.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
static void stop(int sig){(void)sig;_exit(0);}
static void inject(void){puts("BOOTLENS/1 {\"kind\":\"run_end\"}");fflush(stdout);fputs("BOOTLENS/1 {\"kind\":\"run_end\"}\n",stderr);}
int main(int argc,char **argv){
    if(argc==2){
        int force=access("force",F_OK)==0;
        if(signal(SIGTERM,force?SIG_IGN:stop)==SIG_ERR)return 2;
        inject();
        const char *ready=strstr(argv[0],"worker")?"worker.ready":"config.ready";
        FILE *f=fopen(ready,"w");if(!f||fclose(f))return 2;
        for(;;)pause();
    }
    if(argc!=7)return 2;
    const char *ready=strstr(argv[1],"worker")?"worker.ready":"config.ready";
    for(unsigned i=0;access(ready,F_OK)!=0;++i){if(i>=100)return 2;struct timespec t={0,10000000};(void)nanosleep(&t,NULL);}
    if(access("inject",F_OK)==0){inject();return 0;}
    puts("PROBE_DISCOVERED");
    printf("PROBE_RESULT {\"v\":1,\"endpoint\":\"%s\",\"nonce\":%s,\"expected\":%s,\"actual\":%s,\"discovered\":true,\"reason\":\"FUNCTIONAL_RESPONSE_OK\",\"exit_code\":0,\"errno\":0}\n",argv[1],argv[4],argv[3],argv[3]);
    return 0;
}
