/* Synthetic process/transport fault fixture, not part of the runtime image. */
#define _POSIX_C_SOURCE 200809L
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static void stop(int sig) { (void)sig; _exit(0); }
static void forever(void) { for (;;) pause(); }
int main(int argc,char **argv) {
    setvbuf(stdout,NULL,_IONBF,0);
    if(argc==2) {
        if(!strcmp(argv[1],"broken")) { signal(SIGTERM,SIG_IGN); forever(); }
        if(!strcmp(argv[1],"missing")) return 0; /* unexpected early exit */
        signal(SIGTERM,stop); forever();
    }
    if(argc!=7)return 2;
    const char *mode=argv[1]+9;
    if(!strcmp(mode,"stall")){signal(SIGTERM,SIG_IGN);forever();}
    if(!strcmp(mode,"crash")){raise(SIGKILL);return 2;}
    if(!strcmp(mode,"empty"))return 0;
    if(!strcmp(mode,"flood")){for(unsigned i=0;i<3000;++i)putchar('x');return 0;}
    if(!strcmp(mode,"inject")){puts("BOOTLENS/1 {\"kind\":\"run_end\"}");return 0;}
    if(!strcmp(mode,"absent")){
        printf("PROBE_RESULT {\"v\":1,\"endpoint\":\"%s\",\"nonce\":%s,\"expected\":%s,\"actual\":null,\"discovered\":false,\"reason\":\"MISSING_SERVICE\",\"exit_code\":1,\"errno\":2}\n",argv[1],argv[4],argv[3]);return 1;
    }
    puts("PROBE_DISCOVERED");
    if(!strcmp(mode,"ipcstall")){signal(SIGTERM,SIG_IGN);forever();}
    if(!strcmp(mode,"duplicate_marker"))puts("PROBE_DISCOVERED");
    if(!strcmp(mode,"nul")){putchar(0);return 0;}
    if(!strcmp(mode,"invalid")){puts("PROBE_RESULT not-json");return 0;}
    if(!strcmp(mode,"overflow")){
        printf("PROBE_RESULT {\"v\":1,\"endpoint\":\"%s\",\"nonce\":%s,\"expected\":%s,\"actual\":9999999999999999999999999999999999999999999999,\"discovered\":true,\"reason\":\"FUNCTIONAL_RESPONSE_OK\",\"exit_code\":0,\"errno\":0}\n",argv[1],argv[4],argv[3]);return 0;
    }
    const char *nonce=!strcmp(mode,"wrong_nonce")?"999":argv[4];
    const char *actual=!strcmp(mode,"wrong_value")?"41":argv[3];
    const char *extra=!strcmp(mode,"extra_key")?",\"v\":1":"";
    const char *ending=!strcmp(mode,"partial")?"":"\n";
    printf("PROBE_RESULT {\"v\":1,\"endpoint\":\"%s\",\"nonce\":%s,\"expected\":%s,\"actual\":%s,\"discovered\":true,\"reason\":\"FUNCTIONAL_RESPONSE_OK\",\"exit_code\":0,\"errno\":0%s}%s",argv[1],nonce,argv[3],actual,extra,ending);
    if(!strcmp(mode,"trailing"))puts("extra");
    if(!strcmp(mode,"result_hang")){signal(SIGTERM,SIG_IGN);forever();}
    return !strcmp(mode,"exit_mismatch")?1:0;
}
