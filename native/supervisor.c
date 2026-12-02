#define _POSIX_C_SOURCE 200809L
#include "supervisor.h"
#include "protocol.h"
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
extern char **environ;
#define CAP 1024u
#define LINE_CAP 512u
static int now_ms(uint64_t *out) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) < 0 || t.tv_sec < 0 || t.tv_nsec < 0 || t.tv_nsec >= 1000000000L ||
        (uint64_t)t.tv_sec > (UINT64_MAX - 120000u)/1000u) return -1;
    *out = (uint64_t)t.tv_sec * 1000u + (uint64_t)t.tv_nsec/1000000u;
    return 0;
}
static uint64_t min64(uint64_t a, uint64_t b) { return a < b ? a : b; }
static void pause_poll(void) { struct timespec t = {0, 5000000}; (void)nanosleep(&t, NULL); }
static int cancelled(const bl_supervisor *s) { return s->cancel && *s->cancel; }
static bl_probe_result outcome(int code, const char *reason, int found) {
    return (bl_probe_result){code, found, 0, 0, 0, reason};
}
int bl_supervisor_init(bl_supervisor *s, uint32_t ms, const volatile sig_atomic_t *cancel) {
    uint64_t n;
    if (!s || ms <= BL_CLEANUP_MS || ms > 120000u || now_ms(&n)) return -1;
    memset(s, 0, sizeof *s); s->deadline = n + ms;
    s->work_deadline = s->deadline - BL_CLEANUP_MS; s->cancel = cancel;
    return 0;
}
/* Only this owner calls waitpid, and only for a registered, unreaped child.
 * ECHILD loses ownership: never signal a possibly reused PID. */
static int reap(bl_supervisor *s, bl_child *c) {
    if (!c->active) return 1;
    pid_t p = waitpid(c->pid, &c->status, WNOHANG);
    if (p == c->pid) { c->active = 0; ++s->reap_count; return 1; }
    if (p == 0 || (p < 0 && errno == EINTR)) return 0;
    s->ownership_error = 1;
    if (p < 0 && errno == ECHILD) c->active = 0;
    return -1;
}
static int services_alive(bl_supervisor *s) {
    for (unsigned i = 0; i < BL_MAX_CHILDREN; ++i) {
        bl_child *c = &s->children[i];
        if (c->active && c->service && reap(s,c) != 0) s->unexpected_exit = 1;
    }
    return !s->ownership_error && !s->unexpected_exit;
}
static int signal_owned(bl_supervisor *s, bl_child *c, int sig) {
    if (!c->active) return 0;
    int r=reap(s,c);
    if (r != 0) {
        if (r==1 && c->service && sig==SIGTERM) s->unexpected_exit=1;
        return s->ownership_error || s->unexpected_exit ? -1 : 0;
    }
    if (kill(c->pid,sig) < 0 && errno != ESRCH) { s->ownership_error=1; return -1; }
    if (sig == SIGTERM) ++s->term_count; else ++s->kill_count;
    return 0;
}
static int spawn_owned(bl_supervisor *s, const char *path, char *const argv[], int fd, int rd, int service, bl_child **out) {
    uint64_t n;
    if (s->faulted || s->sealed || !path || !*path || cancelled(s) || now_ms(&n) || n >= s->work_deadline || !services_alive(s)) return -1;
    bl_child *c = NULL;
    for (unsigned i=0;i<BL_MAX_CHILDREN;++i) if (!s->children[i].active) { c=&s->children[i]; break; }
    if (!c) return -1;
    posix_spawn_file_actions_t a;
    if (posix_spawn_file_actions_init(&a)) return -1;
    int e = posix_spawn_file_actions_addopen(&a,STDIN_FILENO,"/dev/null",O_RDONLY,0);
    if (!e) e=posix_spawn_file_actions_addopen(&a,STDERR_FILENO,"/dev/null",O_WRONLY,0);
    if (!e) e=fd>=0 ? posix_spawn_file_actions_adddup2(&a,fd,STDOUT_FILENO) : posix_spawn_file_actions_addopen(&a,STDOUT_FILENO,"/dev/null",O_WRONLY,0);
    if (!e && fd>=0) e=posix_spawn_file_actions_addclose(&a,fd);
    if (!e && rd>=0) e=posix_spawn_file_actions_addclose(&a,rd);
    pid_t p;
    posix_spawnattr_t attr;
    int attr_rc=posix_spawnattr_init(&attr);
    if (!e && attr_rc) e=attr_rc;
    if (!e) {
        sigset_t mask, defaults;
        if (sigemptyset(&mask)<0 || sigemptyset(&defaults)<0 ||
            sigaddset(&defaults,SIGTERM)<0 || sigaddset(&defaults,SIGINT)<0 ||
            sigaddset(&defaults,SIGPIPE)<0 || sigaddset(&defaults,SIGCHLD)<0) e=EINVAL;
        if (!e) e=posix_spawnattr_setsigmask(&attr,&mask);
        if (!e) e=posix_spawnattr_setsigdefault(&attr,&defaults);
        if (!e) e=posix_spawnattr_setflags(&attr,POSIX_SPAWN_SETSIGMASK|POSIX_SPAWN_SETSIGDEF);
        if (!e) e=posix_spawn(&p,path,&a,&attr,argv,environ);
    }
    if (!attr_rc) (void)posix_spawnattr_destroy(&attr);
    (void)posix_spawn_file_actions_destroy(&a);
    if (e || p<=0) return -1;
    *c=(bl_child){p,0,1,service}; *out=c;
    return 0;
}
int bl_supervisor_launch(bl_supervisor *s, const char *path, const char *mode) {
    if (!s) return -1;
    unsigned active=0;
    for(unsigned i=0;i<BL_MAX_CHILDREN;++i) if(s->children[i].active) ++active;
    if (active>=2 || !mode || (strcmp(mode,"healthy") && strcmp(mode,"broken") && strcmp(mode,"delayed") && strcmp(mode,"missing"))) {s->faulted=1;return -1;}
    char *argv[]={(char *)path,(char *)mode,NULL}; bl_child *c;
    int rc=spawn_owned(s,path,argv,-1,-1,1,&c);
    if(rc)s->faulted=1;
    return rc;
}
static int options_ok(const bl_probe_options *o) {
    if (!o || !o->endpoint || strncmp(o->endpoint,"bootlens/",9) || o->operand<BL_OPERAND_MIN || o->operand>BL_OPERAND_MAX ||
        !o->discovery_ms || o->discovery_ms>10000 || !o->ipc_ms || o->ipc_ms>10000) return 0;
    const char *p=o->endpoint+9; if (*p<'a'||*p>'z') return 0;
    size_t n=0; for (;*p;++p) if (++n>32 || !((*p>='a'&&*p<='z')||(*p>='0'&&*p<='9')||*p=='_'||*p=='-')) return 0;
    return 1;
}
/* Exact canonical producer format, not a general JSON parser. Reconstruct
 * the entire record after parsing only bounded numeric fields. No extras,
 * reordered keys, duplicates, escaped names, whitespace or trailing bytes. */
static int parse_record(const char *line, const bl_probe_options *o, int found, bl_probe_result *out) {
    const char *a=strstr(line,"\"actual\":"); const char *e=strstr(line,"\"errno\":");
    if (!a || !e) return -1;
    a+=9; e+=8; char *end; int has=1; int32_t value=0;
    if (!strncmp(a,"null,",5)) has=0;
    else { errno=0; intmax_t x=strtoimax(a,&end,10); if (errno||end==a||*end!=','||x<INT32_MIN||x>INT32_MAX) return -1; value=(int32_t)x; }
    errno=0; intmax_t err=strtoimax(e,&end,10); if(errno||end==e||strcmp(end,"}")||err<0||err>INT32_MAX) return -1;
    struct rule {const char *reason; int code, found, actual;};
    static const struct rule rules[]={
        {"FUNCTIONAL_RESPONSE_OK",0,1,1},{"INVALID_RESPONSE",1,1,1},{"IPC_TIMEOUT",1,1,0},
        {"MISSING_SERVICE",1,0,0},{"INVALID_PROTOCOL",2,1,0},{"IPC_ERROR",2,-1,0},
        {"DISCOVERY_ERROR",2,0,0},{"DISCOVERY_STALLED",2,0,0},{"INTERNAL_ERROR",2,-1,0}};
    char actual[32]="null", expected[LINE_CAP];
    if(has) (void)snprintf(actual,sizeof actual,"%" PRId32,value);
    for(size_t i=0;i<sizeof rules/sizeof rules[0];++i){
        const struct rule *r=&rules[i];
        if((r->found>=0 && r->found!=found)||r->actual!=has) continue;
        if(r->code==0 && (value!=o->expected||err)) continue;
        if(has && r->code==1 && (value==o->expected||err)) continue;
        if(!strcmp(r->reason,"MISSING_SERVICE") && err!=ENOENT) continue;
        if(!strcmp(r->reason,"IPC_TIMEOUT") && err!=0 && err!=ETIMEDOUT) continue;
        if(!strcmp(r->reason,"INVALID_PROTOCOL") && err) continue;
        if(!strcmp(r->reason,"DISCOVERY_ERROR") && (!err||err==ENOENT)) continue;
        if(!strcmp(r->reason,"DISCOVERY_STALLED") && err) continue;
        int n=snprintf(expected,sizeof expected,"PROBE_RESULT {\"v\":1,\"endpoint\":\"%s\",\"nonce\":%" PRIu32 ",\"expected\":%" PRId32 ",\"actual\":%s,\"discovered\":%s,\"reason\":\"%s\",\"exit_code\":%d,\"errno\":%d}",o->endpoint,o->nonce,o->expected,actual,found?"true":"false",r->reason,r->code,(int)err);
        if(n>=0 && (size_t)n<sizeof expected && !strcmp(line,expected)) {
            *out=(bl_probe_result){r->code,found,has,value,(int)err,r->reason}; return 0;
        }
    }
    return -1;
}
static bl_probe_result probe_impl(bl_supervisor *s, const char *path, const bl_probe_options *o) {
    uint64_t n, stage;
    if(!s||s->sealed||s->faulted||!options_ok(o)||now_ms(&n)) return outcome(2,"INTERNAL_ERROR",0);
    if(cancelled(s)||n>=s->work_deadline||s->work_deadline-n<(uint64_t)o->discovery_ms+o->ipc_ms+2u*BL_TRANSPORT_GRACE_MS) return outcome(2,"SCENARIO_TIMEOUT",0);
    if(!services_alive(s)) return outcome(2,"LAUNCH_ERROR",0);
    int f[2]; if(pipe(f)<0) return outcome(2,"INTERNAL_ERROR",0);
    /* Production requires standard descriptors open; reject collisions. */
    if(f[0]<=2||f[1]<=2||fcntl(f[0],F_SETFL,O_NONBLOCK)<0||fcntl(f[0],F_SETFD,FD_CLOEXEC)<0||fcntl(f[1],F_SETFD,FD_CLOEXEC)<0){close(f[0]);close(f[1]);return outcome(2,"INTERNAL_ERROR",0);}
    char operand[32], expected[32],nonce[32],discovery[32],ipc[32];
    (void)snprintf(operand,sizeof operand,"%" PRId32,o->operand); (void)snprintf(expected,sizeof expected,"%" PRId32,o->expected);
    (void)snprintf(nonce,sizeof nonce,"%" PRIu32,o->nonce); (void)snprintf(discovery,sizeof discovery,"%" PRIu32,o->discovery_ms); (void)snprintf(ipc,sizeof ipc,"%" PRIu32,o->ipc_ms);
    char *argv[]={(char *)path,(char *)o->endpoint,operand,expected,nonce,discovery,ipc,NULL}; bl_child *c;
    stage=min64(s->work_deadline,n+o->discovery_ms+BL_TRANSPORT_GRACE_MS);
    if(spawn_owned(s,path,argv,f[1],f[0],0,&c)){close(f[0]);close(f[1]);return outcome(2,"LAUNCH_ERROR",0);}
    close(f[1]);
    char line[LINE_CAP]; size_t used=0,total=0; int found=0,terminal=0,eof=0;
    bl_probe_result result=outcome(2,"PROBE_RESULT_INVALID",0);
    for(;;){
        if(now_ms(&n)){result=outcome(2,"INTERNAL_ERROR",found);break;}
        if(cancelled(s)||n>=s->work_deadline){result=outcome(2,"SCENARIO_TIMEOUT",found);break;}
        if(n>=stage){result=outcome(2,found||terminal?"SCENARIO_TIMEOUT":"DISCOVERY_STALLED",found);break;}
        if(!services_alive(s)){result=outcome(2,"LAUNCH_ERROR",found);break;}
        if(!eof){
            unsigned char b[256]; ssize_t got=read(f[0],b,sizeof b);
            if(got==0)eof=1;
            else if(got<0 && errno!=EAGAIN && errno!=EWOULDBLOCK && errno!=EINTR){result=outcome(2,"PROBE_RESULT_INVALID",found);break;}
            else if(got>0){
                total+=(size_t)got; if(total>CAP) goto invalid;
                for(ssize_t j=0;j<got;++j){
                    if(now_ms(&n)){result=outcome(2,"INTERNAL_ERROR",found);goto done;}
                    if(n>=stage||n>=s->work_deadline){result=outcome(2,found||terminal?"SCENARIO_TIMEOUT":"DISCOVERY_STALLED",found);goto done;}
                    if(terminal||b[j]==0||b[j]>127) goto invalid;
                    if(b[j]=='\n'){
                        line[used]=0; used=0;
                        if(!strcmp(line,"PROBE_DISCOVERED")){
                            if(found)goto invalid;
                            found=1; stage=min64(s->work_deadline,n+o->ipc_ms+BL_TRANSPORT_GRACE_MS);
                        }else{
                            if(parse_record(line,o,found,&result))goto invalid;
                            terminal=1;
                        }
                    }else{if(used>=sizeof line-1)goto invalid;line[used++]=(char)b[j];}
                }
            }
        }
        int reaped=reap(s,c);
        if(reaped<0){result=outcome(2,"PROBE_CRASH",found);break;}
        if(reaped && !WIFEXITED(c->status)){result=outcome(2,"PROBE_CRASH",found);break;}
        if(reaped && eof){
            if(!terminal||used||WEXITSTATUS(c->status)!=result.code) result=outcome(2,"PROBE_RESULT_INVALID",found);
            break;
        }
        pause_poll();
    }
    goto done;
invalid: result=outcome(2,"PROBE_RESULT_INVALID",found);
done: close(f[0]); return result;
}
bl_probe_result bl_supervisor_probe(bl_supervisor *s, const char *path, const bl_probe_options *o) {
    bl_probe_result r=probe_impl(s,path,o);
    if(s&&r.code==2)s->faulted=1;
    return r;
}
/* All live children are signalled concurrently, not per-child unbounded waits.
 * A forced service kill is conservatively a cleanup error even if reaped. */
int bl_supervisor_cleanup(bl_supervisor *s){
    if(!s)return -1;
    uint64_t n; if(now_ms(&n))return -1;
    s->sealed=1;
    int failed=s->cleanup_failed||s->ownership_error||s->unexpected_exit||n>=s->deadline;
    for(unsigned i=0;i<BL_MAX_CHILDREN;++i){
        bl_child *c=&s->children[i]; if(!c->active)continue;
        int r=reap(s,c); if(r<0 || (r==1 && c->service))failed=1;
        if(c->active && signal_owned(s,c,SIGTERM))failed=1;
    }
    uint64_t term_until=min64(s->deadline,n+250u); int forced=0;
    for(;;){
        unsigned active=0;
        for(unsigned i=0;i<BL_MAX_CHILDREN;++i){
            bl_child *c=&s->children[i]; if(!c->active)continue;
            int r=reap(s,c); if(r<0)failed=1;
            if(r==1 && c->service && (!WIFEXITED(c->status)||WEXITSTATUS(c->status)!=0))failed=1;
            active+=(unsigned)c->active;
        }
        if(!active)break;
        if(now_ms(&n)){failed=1;break;}
        if(!forced && n>=term_until){
            forced=1;
            for(unsigned i=0;i<BL_MAX_CHILDREN;++i){bl_child *c=&s->children[i];if(c->active){if(c->service)failed=1;if(signal_owned(s,c,SIGKILL))failed=1;}}
        }
        if(n>=s->deadline){failed=1;break;}
        pause_poll();
    }
    s->cleanup_failed=failed||s->ownership_error||s->unexpected_exit;
    return s->cleanup_failed?-1:0;
}
