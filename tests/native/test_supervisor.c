/* Runs on Linux and QNX. Native mode additionally exercises real QNX IPC. */
#define _POSIX_C_SOURCE 200809L
#include "supervisor.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
static unsigned count,failed;
static void check(const char *label,int ok){++count; if(!ok)++failed;printf("SUPERVISOR_TEST %s %s\n",label,ok?"PASS":"FAIL");}
static void delay(void){struct timespec t={0,150000000};(void)nanosleep(&t,NULL);}
static int no_children(void){int st; errno=0;return waitpid(-1,&st,WNOHANG)==-1&&errno==ECHILD;}
static void synthetic(const char *mode,const char *reason,int code,int found,int forced){
    bl_supervisor s; char endpoint[64]; (void)snprintf(endpoint,sizeof endpoint,"bootlens/%s",mode);
    bl_probe_options o={endpoint,21,42,7,300,300};
    if(bl_supervisor_init(&s,4000,NULL)){check(mode,0);return;}
    bl_probe_result r=bl_supervisor_probe(&s,"./test_supervisor_peer",&o);
    int clean=bl_supervisor_cleanup(&s);
    int ok=r.code==code&&!strcmp(r.reason,reason)&&r.discovered==found&&clean==0&&s.reap_count==1&&no_children();
    if(forced)ok=ok&&s.term_count==1&&s.kill_count==1;
    if(code==0)ok=ok&&r.has_actual&&r.actual==42;
    printf("SUPERVISOR_RESULT %s code=%d reason=%s found=%d term=%u kill=%u reap=%u cleanup=%d\n",mode,r.code,r.reason,r.discovered,s.term_count,s.kill_count,s.reap_count,clean);
    check(mode,ok);
}
static void service_case(const char *mode,int forced,int early){
    bl_supervisor s; if(bl_supervisor_init(&s,4000,NULL)){check(mode,0);return;}
    int launch=bl_supervisor_launch(&s,"./test_supervisor_peer",mode);delay();
    int clean=bl_supervisor_cleanup(&s);
    int ok=launch==0&&s.reap_count==1&&no_children()&&((forced||early)?clean!=0:clean==0);
    if(forced)ok=ok&&s.term_count==1&&s.kill_count==1;
    if(early)ok=ok&&s.term_count==0&&s.kill_count==0;
    check(forced?"service_forced":early?"service_early_exit":"service_term",ok);
}
static void other(void){
    bl_supervisor s; bl_probe_options o={"bootlens/ok",21,42,7,300,300};
    int ok=bl_supervisor_init(&s,2000,NULL)==0;
    bl_probe_result r=bl_supervisor_probe(&s,"./test_supervisor_peer",&o);
    check("cleanup_reserve",ok&&r.code==2&&!strcmp(r.reason,"SCENARIO_TIMEOUT")&&bl_supervisor_cleanup(&s)==0&&s.reap_count==0);
    volatile sig_atomic_t cancel=0;
    ok=bl_supervisor_init(&s,4000,&cancel)==0&&bl_supervisor_launch(&s,"./test_supervisor_peer","healthy")==0;
    delay();cancel=1;r=bl_supervisor_probe(&s,"./test_supervisor_peer",&o);
    check("cancel_cleanup",ok&&r.code==2&&!strcmp(r.reason,"SCENARIO_TIMEOUT")&&bl_supervisor_cleanup(&s)==0&&s.reap_count==1&&no_children());
    ok=bl_supervisor_init(&s,4000,NULL)==0;
    r=bl_supervisor_probe(&s,"./no-such-bootlens-executable",&o);
    check("spawn_failure",ok&&r.code==2&&!strcmp(r.reason,"LAUNCH_ERROR")&&bl_supervisor_cleanup(&s)==0&&s.reap_count==0&&no_children());
}
static void ownership(void){
    bl_supervisor s; bl_probe_options o={"bootlens/ok",21,42,7,300,300};
    int ok=bl_supervisor_init(&s,6000,NULL)==0;
    if(bl_supervisor_launch(&s,"./test_supervisor_peer","healthy"))ok=0;
    if(bl_supervisor_launch(&s,"./test_supervisor_peer","healthy"))ok=0;
    delay();
    for(unsigned i=0;i<2;++i){o.nonce++;bl_probe_result r=bl_supervisor_probe(&s,"./test_supervisor_peer",&o);if(r.code!=0)ok=0;}
    if(bl_supervisor_cleanup(&s)||s.reap_count!=4||!no_children())ok=0;
    check("two_services_two_probes",ok);
    check("sealed_after_cleanup",bl_supervisor_launch(&s,"./test_supervisor_peer","healthy")!=0&&no_children());
    /* This process is not registered with the supervisor. Only the test owns it. */
    pid_t other_pid=fork();
    if(other_pid==0){for(;;)pause();}
    if(other_pid<0){check("unrelated_process",0);return;}
    ok=bl_supervisor_init(&s,4000,NULL)==0;
    if(bl_supervisor_launch(&s,"./test_supervisor_peer","healthy"))ok=0;
    delay();
    if(bl_supervisor_cleanup(&s)||s.reap_count!=1||kill(other_pid,0))ok=0;
    int st; pid_t p=waitpid(other_pid,&st,WNOHANG);
    if(p==0){if(kill(other_pid,SIGKILL)||waitpid(other_pid,&st,0)!=other_pid)ok=0;}else ok=0;
    check("unrelated_process",ok&&no_children());
    ok=bl_supervisor_init(&s,4000,NULL)==0;
    o.endpoint="bootlens/invalid";
    bl_probe_result r=bl_supervisor_probe(&s,"./test_supervisor_peer",&o);
    if(r.code!=2)ok=0;
    o.endpoint="bootlens/ok";
    r=bl_supervisor_probe(&s,"./test_supervisor_peer",&o);
    if(r.code!=2||bl_supervisor_cleanup(&s)||s.reap_count!=1)ok=0;
    check("fault_latched",ok&&no_children());
}
static void actual(const char *service,const char *mode,const char *reason,int code,int found,int has,int value){
    bl_supervisor s; char path[32],endpoint[32],label[64];
    (void)snprintf(path,sizeof path,"./bl-%s",service);(void)snprintf(endpoint,sizeof endpoint,"bootlens/%s",service);(void)snprintf(label,sizeof label,"native-%s-%s",service,mode);
    bl_probe_options o={endpoint,21,42,7,1000,300};
    if(bl_supervisor_init(&s,6000,NULL)){check(label,0);return;}
    int launch=bl_supervisor_launch(&s,path,mode);
    bl_probe_result r=bl_supervisor_probe(&s,"./bl-probe",&o);
    int clean=bl_supervisor_cleanup(&s);
    printf("SUPERVISOR_RESULT %s code=%d reason=%s found=%d term=%u kill=%u reap=%u cleanup=%d\n",label,r.code,r.reason,r.discovered,s.term_count,s.kill_count,s.reap_count,clean);
    check(label,launch==0&&r.code==code&&!strcmp(r.reason,reason)&&r.discovered==found&&r.has_actual==has&&(!has||r.actual==value)&&clean==0&&s.reap_count==2&&s.kill_count==0&&no_children());
}
int main(int argc,char **argv){
    alarm(90);setvbuf(stdout,NULL,_IONBF,0);
    if(argc!=2 || (strcmp(argv[1],"portable")&&strcmp(argv[1],"native")))return 2;
    synthetic("ok","FUNCTIONAL_RESPONSE_OK",0,1,0);
    synthetic("absent","MISSING_SERVICE",1,0,0);
    synthetic("stall","DISCOVERY_STALLED",2,0,1);
    synthetic("ipcstall","SCENARIO_TIMEOUT",2,1,1);
    synthetic("crash","PROBE_CRASH",2,0,0);
    synthetic("empty","PROBE_RESULT_INVALID",2,0,0);
    synthetic("flood","PROBE_RESULT_INVALID",2,0,0);
    synthetic("inject","PROBE_RESULT_INVALID",2,0,0);
    const char *bad[]={"duplicate_marker","nul","invalid","overflow","wrong_nonce","wrong_value","extra_key","partial","trailing","exit_mismatch"};
    for(size_t i=0;i<sizeof bad/sizeof bad[0];++i)synthetic(bad[i],"PROBE_RESULT_INVALID",2,1,0);
    synthetic("result_hang","SCENARIO_TIMEOUT",2,1,1);
    service_case("healthy",0,0);service_case("broken",1,0);service_case("missing",0,1);other();ownership();
    if(!strcmp(argv[1],"native")){
        const char *services[]={"config","worker"};
        for(unsigned i=0;i<2;++i){actual(services[i],"healthy","FUNCTIONAL_RESPONSE_OK",0,1,1,42);actual(services[i],"broken","INVALID_RESPONSE",1,1,1,41);actual(services[i],"delayed","IPC_TIMEOUT",1,1,0,0);actual(services[i],"missing","MISSING_SERVICE",1,0,0,0);}
    }
    printf("SUPERVISOR_TESTS: %s (%u scenarios, %u failed)\n",failed?"FAIL":"PASS",count,failed);return failed?1:0;
}
