#include "plan.h"
#include "protocol.h"
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
#include <stdlib.h>

int bl_plan_validate(const bl_plan *p) {
    if (!p || p->timeout_ms > 120000u || p->count > 4u) return -1;
    unsigned present=0, required=0, launched=0, probed=0;
    uint64_t budget=BL_CLEANUP_MS;
    for (unsigned i=0;i<2;++i) {
        const bl_plan_service *s=&p->services[i];
        if (!s->present) continue;
        if(s->present!=1 || s->required>1 || s->requires>3 || (s->requires & (1u<<i)) ||
           s->operand<BL_OPERAND_MIN || s->operand>BL_OPERAND_MAX || !s->discovery_ms || s->discovery_ms>10000 || !s->ipc_ms || s->ipc_ms>10000) return -1;
        present|=1u<<i; if(s->required) required|=1u<<i;
        budget+=(uint64_t)s->discovery_ms+s->ipc_ms+2u*BL_TRANSPORT_GRACE_MS;
    }
    if (!required || budget>p->timeout_ms || (p->services[0].requires && p->services[1].requires)) return -1;
    for(unsigned i=0;i<2;++i) if(p->services[i].present && ((p->services[i].requires & ~present) || (p->services[i].required && (p->services[i].requires & ~required)))) return -1;
    for(unsigned i=0;i<p->count;++i) {
        const bl_plan_op *o=&p->ops[i];
        if(o->service>=2 || o->source>=31 || !o->first || o->last<o->first || o->last>262144u) return -1;
        if(i && (o->source<p->ops[i-1].source || (o->source==p->ops[i-1].source && o->first<=p->ops[i-1].last))) return -1;
        unsigned bit=1u<<o->service;
        if(!(present&bit)) return -1;
        if(o->kind=='L') { if(o->mode>=4 || (launched&bit)) return -1; launched|=bit; }
        else if(o->kind=='P') { if(o->mode || !(launched&bit) || (probed&bit)) return -1; probed|=bit; }
        else return -1;
    }
    return launched==present && probed==present ? 0 : -1;
}
/* Exact ASCII token framing. Parse bounded decimal with no overflow or aliases. */
static int number(const char *s, int64_t lo, int64_t hi, int64_t *out) {
    if(!s || !*s) return -1;
    char *end; errno=0; intmax_t n=strtoimax(s,&end,10);
    char canonical[32]; int len=snprintf(canonical,sizeof canonical,"%" PRIdMAX,n);
    if(errno || *end || n<lo || n>hi || len<0 || (size_t)len>=sizeof canonical || strcmp(s,canonical)) return -1;
    *out=(int64_t)n; return 0;
}
static int tokens(char *line, char **v, unsigned count) {
    for(unsigned i=0;i<count;++i) {
        if(!*line || *line==' ')return -1;
        v[i]=line; char *space=strchr(line,' ');
        if(i+1==count)return space?-1:0;
        if(!space)return -1;
        *space=0; line=space+1;
    }
    return -1;
}
static char *next_line(char **cursor) {
    char *line=*cursor, *end=strchr(line,'\n'); if(!end)return NULL;
    *end=0; *cursor=end+1; return line;
}
int bl_plan_parse(const char *wire,size_t len,bl_plan *out) {
    if(!wire||!out||!len||len>=BL_PLAN_CAP||wire[len-1]!='\n')return -1;
    for(size_t i=0;i<len;++i)if(wire[i]!='\n' && ((unsigned char)wire[i]<32 || (unsigned char)wire[i]>126))return -1;
    char buf[BL_PLAN_CAP]; memcpy(buf,wire,len);buf[len]=0; char *cur=buf,*v[8],*line;
    int64_t a[7]; bl_plan p={0};
    line=next_line(&cur); if(!line||tokens(line,v,4)||strcmp(v[0],"BLPLAN/1")||number(v[1],1,120000,&a[0])||number(v[2],1,2,&a[1])||number(v[3],2,4,&a[2]))return -1;
    p.timeout_ms=(uint32_t)a[0]; unsigned ns=(unsigned)a[1]; p.count=(unsigned)a[2];
    if(p.count!=2*ns)return -1;
    int previous=-1;
    for(unsigned i=0;i<ns;++i){
        line=next_line(&cur);if(!line||tokens(line,v,8)||strcmp(v[0],"S"))return -1;
        const int64_t lo[]={0,0,0,BL_OPERAND_MIN,INT32_MIN,1,1},hi[]={1,1,3,BL_OPERAND_MAX,INT32_MAX,10000,10000};
        for(unsigned j=0;j<7;++j)if(number(v[j+1],lo[j],hi[j],&a[j]))return -1;
        if(a[0]<=previous)return -1;
        previous=(int)a[0];p.services[(unsigned)a[0]]=(bl_plan_service){1,(unsigned)a[1],(unsigned)a[2],(int32_t)a[3],(int32_t)a[4],(uint32_t)a[5],(uint32_t)a[6]};
    }
    for(unsigned i=0;i<p.count;++i){
        line=next_line(&cur);if(!line||tokens(line,v,6)||(strcmp(v[0],"L")&&strcmp(v[0],"P")))return -1;
        const int64_t hi[]={1,3,30,262144,262144};
        for(unsigned j=0;j<5;++j)if(number(v[j+1],0,hi[j],&a[j]))return -1;
        p.ops[i]=(bl_plan_op){v[0][0],(unsigned)a[0],(unsigned)a[1],(unsigned)a[2],(unsigned)a[3],(unsigned)a[4]};
    }
    if(*cur||bl_plan_validate(&p))return -1;
    *out=p;return 0;
}
static int event(bl_plan_emit emit,void *ctx,bl_plan_event_kind kind,unsigned op,int service,int dep,int32_t expected,bl_probe_result r){
    bl_plan_event e={kind,op,service,dep,expected,r};return emit(ctx,&e);
}
bl_plan_result bl_plan_execute(const bl_plan *p,const char *const paths[3],const volatile sig_atomic_t *cancel,bl_plan_emit emit,void *ctx){
    static const char *const defaults[]={"/proc/boot/bl-config","/proc/boot/bl-worker","/proc/boot/bl-probe"};
    static const char *const endpoints[]={"bootlens/config","bootlens/worker"};
    static const char *const modes[]={"healthy","broken","delayed","missing"};
    bl_plan_result out={2,0,0,0,0,0};bl_supervisor sup;
    if(!emit||bl_plan_validate(p))return out;
    if(!paths)paths=defaults;
    if(!paths[0]||!paths[1]||!paths[2]||bl_supervisor_init(&sup,p->timeout_ms,cancel))return out;
    enum {UNKNOWN,PASSED,FAILED,BLOCKED} states[2]={UNKNOWN,UNKNOWN};
    bl_probe_result none={0,0,0,0,0,NULL}; const char *fault=NULL; int fault_sid=-1;unsigned i=0;
    for(;i<p->count;++i){
        const bl_plan_op *o=&p->ops[i];unsigned sid=o->service;const bl_plan_service *s=&p->services[sid];fault_sid=(int)sid;
        if(cancel&&*cancel){fault="SCENARIO_TIMEOUT";break;}
        if(o->kind=='L'){
            int blocked=-1;
            for(unsigned d=0;d<2;++d)if((s->requires&(1u<<d))&&(states[d]==FAILED||states[d]==BLOCKED)){blocked=(int)d;break;}
            if(blocked>=0){states[sid]=BLOCKED;++out.blocked;if(event(emit,ctx,BL_BLOCKED,i,(int)sid,blocked,s->expected,none)){fault="INTERNAL_ERROR";break;}continue;}
            if(bl_supervisor_launch(&sup,paths[sid],modes[o->mode])){fault="LAUNCH_ERROR";break;}
            ++out.launched;if(event(emit,ctx,BL_LAUNCH,i,(int)sid,-1,s->expected,none)){fault="INTERNAL_ERROR";break;}
            for(unsigned d=0;d<2;++d)if((s->requires&(1u<<d))&&states[d]!=PASSED){++out.order_violations;if(event(emit,ctx,BL_ORDER,i,(int)sid,(int)d,s->expected,none)){fault="INTERNAL_ERROR";break;}}
            if(fault)break;
        }else{
            if(states[sid]==BLOCKED)continue;
            bl_probe_options options={endpoints[sid],s->operand,s->expected,i+1u,s->discovery_ms,s->ipc_ms};
            bl_probe_result r=bl_supervisor_probe(&sup,paths[2],&options);
            if(r.discovered&&event(emit,ctx,BL_CHANNEL,i,(int)sid,-1,s->expected,r)){fault="INTERNAL_ERROR";break;}
            if(r.code==2){fault=r.reason;break;}
            states[sid]=r.code==0?PASSED:FAILED;++out.probed;
            if(event(emit,ctx,BL_READINESS,i,(int)sid,-1,s->expected,r)){fault="INTERNAL_ERROR";break;}
        }
    }
    if(fault){bl_probe_result r={2,0,0,0,0,fault};(void)event(emit,ctx,BL_ERROR,i,fault_sid,-1,0,r);}
    out.cleanup_failed=bl_supervisor_cleanup(&sup)!=0;
    if(out.cleanup_failed){bl_probe_result r={2,0,0,0,0,"CLEANUP_ERROR"};(void)event(emit,ctx,BL_ERROR,i,-1,-1,0,r);}
    if(fault||out.cleanup_failed)return out;
    out.code=out.order_violations?1:0;
    for(unsigned s=0;s<2;++s)if(p->services[s].present && p->services[s].required && states[s]!=PASSED)out.code=1;
    return out;
}
