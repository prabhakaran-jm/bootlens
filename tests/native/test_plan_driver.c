/* Test-only driver. Native runs use real M3.6 supervisor, mock runs link a fake. */
#include "plan.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

struct trace { char seen[128]; size_t used; const char *scenario; int bad; };
static int observe(void *ctx,const bl_plan_event *e){
    struct trace *t=ctx; static const char kinds[]="LCRBOE";
    if((unsigned)e->kind>=sizeof kinds-1||t->used+2>=sizeof t->seen)return -1;
    t->seen[t->used++]=kinds[e->kind];t->seen[t->used++]=(char)('0'+e->service);t->seen[t->used]=0;
    if(e->kind==BL_READINESS){
        const char *reason="FUNCTIONAL_RESPONSE_OK";int code=0,has=1;int32_t actual=42;
        if(e->service==0&&!strcmp(t->scenario,"broken")){reason="INVALID_RESPONSE";code=1;actual=41;}
        if(e->service==0&&!strcmp(t->scenario,"missing")){reason="MISSING_SERVICE";code=1;has=0;}
        if(e->service==0&&!strcmp(t->scenario,"delayed")){reason="IPC_TIMEOUT";code=1;has=0;}
        if(!e->result.reason||strcmp(e->result.reason,reason)||e->expected!=42||e->result.code!=code||e->result.has_actual!=has||(has&&e->result.actual!=actual))t->bad=1;
    }
    if((e->kind==BL_BLOCKED||e->kind==BL_ORDER)&&(e->service!=1||e->prerequisite!=0))t->bad=1;
    printf("PLAN_OBSERVATION kind=%c op=%u service=%d prerequisite=%d reason=%s actual_present=%d actual=%d\n",kinds[e->kind],e->op_index,e->service,e->prerequisite,e->result.reason?e->result.reason:"none",e->result.has_actual,(int)e->result.actual);
    return 0;
}
int main(int argc,char **argv){
    if(argc!=3)return 2;
    FILE *f=fopen(argv[2],"rb");if(!f)return 2;
    char b[BL_PLAN_CAP];size_t n=fread(b,1,sizeof b,f);int err=ferror(f);if(fclose(f)||err)return 2;
    bl_plan p;
    if(bl_plan_parse(b,n,&p)){puts("PLAN_REJECTED");return 2;}
    if(!strcmp(argv[1],"validate")){puts("PLAN_VALIDATED");return 0;}
    const char *expected_trace=NULL;int expected_code=0;unsigned launches=2,blocked=0,probed=2,order=0;
    if(!strcmp(argv[1],"healthy"))expected_trace="L0C0R0L1C1R1";
    else if(!strcmp(argv[1],"broken")){expected_trace="L0C0R0B1";expected_code=1;launches=1;blocked=1;probed=1;}
    else if(!strcmp(argv[1],"early")){expected_trace="L0L1O1C0R0C1R1";expected_code=1;order=1;}
    else if(!strcmp(argv[1],"missing")){expected_trace="L0R0B1";expected_code=1;launches=1;blocked=1;probed=1;}
    else if(!strcmp(argv[1],"delayed")){expected_trace="L0C0R0B1";expected_code=1;launches=1;blocked=1;probed=1;}
    else return 2;
    struct trace t={{0},0,argv[1],0};const char *paths[]={"./bl-config","./bl-worker","./bl-probe"};
    bl_plan_result r=bl_plan_execute(&p,paths,NULL,observe,&t);
    printf("PLAN_SUMMARY code=%d cleanup=%d launches=%u blocked=%u probed=%u order=%u trace=%s\n",r.code,r.cleanup_failed,r.launched,r.blocked,r.probed,r.order_violations,t.seen);
    int ok=!t.bad&&r.code==expected_code&&!r.cleanup_failed&&r.launched==launches&&r.blocked==blocked&&r.probed==probed&&r.order_violations==order&&!strcmp(t.seen,expected_trace);
    printf("PLAN_TEST %s %s\n",argv[1],ok?"PASS":"FAIL");return ok?0:1;
}
