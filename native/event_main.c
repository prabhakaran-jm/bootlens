/* Single-writer startup entry point. Host binds identities to actual artifacts. */
#define _POSIX_C_SOURCE 200809L
#include "plan.h"
#include <inttypes.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <stdarg.h>

#define RUN_CAP (BL_PLAN_CAP + 256u)
struct writer { char run[37], manifest[65], contract[65], config[65]; unsigned seq, errors; int failed; };
static volatile sig_atomic_t cancelled;
static void stop(int sig) { (void)sig; cancelled=1; }
static int hex(char c) { return (c>='0'&&c<='9')||(c>='a'&&c<='f'); }
static int identity(const char *s,size_t n,int uuid) {
    for(size_t i=0;i<n;++i) {
        if(uuid&&(i==8||i==13||i==18||i==23)) { if(s[i]!='-')return 0; }
        else if(!hex(s[i]))return 0;
    }
    return 1;
}
/* BLRUN/1 UUID MANIFEST CONTRACT CONFIG\n followed by unchanged BLPLAN/1. */
static int header(const char *buf,size_t n,struct writer *w,size_t *offset) {
    const size_t end=8u+36u+1u+64u+1u+64u+1u+64u;
    if(n<=end||memcmp(buf,"BLRUN/1 ",8)||buf[44]!=' '||buf[109]!=' '||buf[174]!=' '||buf[end]!='\n'||
       !identity(buf+8,36,1)||!identity(buf+45,64,0)||!identity(buf+110,64,0)||!identity(buf+175,64,0))return -1;
    memcpy(w->run,buf+8,36);memcpy(w->manifest,buf+45,64);memcpy(w->contract,buf+110,64);memcpy(w->config,buf+175,64);
    *offset=end+1;return 0;
}
/* Only validated identifiers, fixed literals and bounded integers reach this writer. */
static int record(struct writer *w,const char *kind,const char *fmt,...) {
    if(w->failed||w->seq>=2147483647u)return -1;
    char payload[512],line[1024];va_list ap;va_start(ap,fmt);
    int p=vsnprintf(payload,sizeof payload,fmt,ap);va_end(ap);
    if(p<0||(size_t)p>=sizeof payload){w->failed=1;return -1;}
    int n=snprintf(line,sizeof line,"BOOTLENS/1 {\"v\":1,\"run_id\":\"%s\",\"seq\":%u,\"kind\":\"%s\",\"manifest_sha256\":\"%s\",%s}\n",w->run,w->seq+1u,kind,w->manifest,payload);
    if(n<0||(size_t)n>=sizeof line||fwrite(line,1,(size_t)n,stdout)!=(size_t)n||fflush(stdout)==EOF){w->failed=1;return -1;}
    ++w->seq;return 0;
}
static const char *sid(int s) { return s==0?"config":s==1?"worker":NULL; }
static int error_event(struct writer *w,const char *reason,int service) {
    static const char *const reasons[]={"LAUNCH_ERROR","DISCOVERY_ERROR","DISCOVERY_STALLED","INVALID_PROTOCOL","IPC_ERROR","PROBE_CRASH","PROBE_RESULT_INVALID","SCENARIO_TIMEOUT","CLEANUP_ERROR","INTERNAL_ERROR"};
    int ok=0;for(size_t i=0;i<sizeof reasons/sizeof reasons[0];++i)if(reason&&!strcmp(reason,reasons[i])){reason=reasons[i];ok=1;break;}
    if(!ok)reason="INTERNAL_ERROR";
    const char *name=sid(service);int rc;
    if(name)rc=record(w,"run_error","\"reason\":\"%s\",\"service_id\":\"%s\"",reason,name);
    else rc=record(w,"run_error","\"reason\":\"%s\",\"service_id\":null",reason);
    if(!rc)++w->errors;
    return rc;
}
static int observe(void *ctx,const bl_plan_event *e) {
    struct writer *w=ctx;const char *name=sid(e->service),*dep=sid(e->prerequisite);
    if(e->kind==BL_ERROR)return error_event(w,e->result.reason,e->service);
    if(!name)return -1;
    switch(e->kind) {
    case BL_LAUNCH:return record(w,"service_launch","\"service_id\":\"%s\"",name);
    case BL_CHANNEL:return record(w,"channel_found","\"service_id\":\"%s\"",name);
    case BL_BLOCKED:
        if(!dep||e->service==e->prerequisite)return -1;
        return record(w,"service_blocked","\"service_id\":\"%s\",\"prerequisite_id\":\"%s\",\"reason\":\"PREREQUISITE_FAILED\"",name,dep);
    case BL_ORDER: /* Not an event kind in v1; host derives from real order. */
        return dep&&e->service!=e->prerequisite?0:-1;
    case BL_READINESS: {
        const bl_probe_result *r=&e->result;const char *reason=r->reason;
        if(!reason)return -1;
        if(!strcmp(reason,"FUNCTIONAL_RESPONSE_OK")) {if(r->code||!r->discovered||!r->has_actual||r->actual!=e->expected)return -1;}
        else if(!strcmp(reason,"INVALID_RESPONSE")) {if(r->code!=1||!r->discovered||!r->has_actual||r->actual==e->expected)return -1;}
        else if(!strcmp(reason,"IPC_TIMEOUT")) {if(r->code!=1||!r->discovered||r->has_actual)return -1;}
        else if(!strcmp(reason,"MISSING_SERVICE")) {if(r->code!=1||r->discovered||r->has_actual)return -1;}
        else return -1;
        char actual[32]="null";if(r->has_actual)(void)snprintf(actual,sizeof actual,"%" PRId32,r->actual);
        return record(w,"readiness","\"service_id\":\"%s\",\"verdict\":\"%s\",\"reason\":\"%s\",\"expected\":%" PRId32 ",\"actual\":%s",name,r->code?"FAIL":"PASS",reason,e->expected,actual);
    }
    default:return -1;
    }
}
int main(int argc,char **argv) {
    /* In production only the immutable IFS run plan is accepted. Test build
     * uses a local filename and local allowlisted executables, never arbitrary paths. */
#ifdef BL_LOCAL_TEST
    const char *const paths[]={"./bl-config","./bl-worker","./bl-probe"};
    if(argc!=2)return 2;
    const char *file=argv[1];
#else
    const char *const *paths=NULL;
    (void)argv;if(argc!=1)return 2;
    const char *file="/proc/boot/bootlens.plan";
#endif
    struct sigaction sa={0};sa.sa_handler=stop;
    if(sigemptyset(&sa.sa_mask)||sigaction(SIGTERM,&sa,NULL)||sigaction(SIGINT,&sa,NULL))return 2;
    sa.sa_handler=SIG_IGN;if(sigaction(SIGPIPE,&sa,NULL))return 2;
    sa.sa_handler=SIG_DFL;if(sigaction(SIGCHLD,&sa,NULL))return 2;
    FILE *f=fopen(file,"rb");if(!f)return 2;
    char wire[RUN_CAP];size_t n=fread(wire,1,sizeof wire,f);int bad=ferror(f);if(fclose(f)||bad)return 2;
    struct writer w={0};size_t off;
    if(header(wire,n,&w,&off))return 2; /* No trustworthy identity: no fabricated stream. */
    if(record(&w,"run_begin","\"contract_sha256\":\"%s\",\"config_sha256\":\"%s\"",w.contract,w.config))return 2;
    bl_plan p;bl_plan_result r={2,0,0,0,0,0};
    if(n==sizeof wire||bl_plan_parse(wire+off,n-off,&p)) (void)error_event(&w,"INTERNAL_ERROR",-1);
    else if(cancelled) (void)error_event(&w,"SCENARIO_TIMEOUT",-1);
    else r=bl_plan_execute(&p,paths,&cancelled,observe,&w);
    /* plan_execute returns only after owned-child cleanup attempt. */
    if(cancelled && !w.errors)(void)error_event(&w,"SCENARIO_TIMEOUT",-1);
    if(r.cleanup_failed&& !w.errors)(void)error_event(&w,"CLEANUP_ERROR",-1);
    if(r.code==2&&!w.errors)(void)error_event(&w,"INTERNAL_ERROR",-1);
    if(w.failed)return 2; /* No success terminal after an output failure. */
    int code=(w.errors||r.cleanup_failed||cancelled||r.code<0||r.code>2)?2:r.code;
    if(record(&w,"run_end","\"summary\":\"%s\",\"cleanup\":\"%s\"",code==0?"PASS":code==1?"FAIL":"ERROR",r.cleanup_failed?"FAILED":"COMPLETE"))return 2;
    return code;
}
