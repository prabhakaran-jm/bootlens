/* Synthetic state-machine backend for host tests only; never actual IPC evidence. */
#include "supervisor.h"
#include <string.h>
static const char *modes[2];
int bl_supervisor_init(bl_supervisor *s,uint32_t ms,const volatile sig_atomic_t *cancel){(void)ms;(void)cancel;memset(s,0,sizeof *s);modes[0]=modes[1]=NULL;return 0;}
int bl_supervisor_launch(bl_supervisor *s,const char *path,const char *mode){(void)s;unsigned i=!strcmp(path,"./bl-worker");if(modes[i])return -1;modes[i]=mode;return 0;}
bl_probe_result bl_supervisor_probe(bl_supervisor *s,const char *path,const bl_probe_options *o){
    (void)s;(void)path;unsigned i=!strcmp(o->endpoint,"bootlens/worker");const char *m=modes[i];
    if(!m)return (bl_probe_result){2,0,0,0,0,"LAUNCH_ERROR"};
    if(!strcmp(m,"missing"))return (bl_probe_result){1,0,0,0,2,"MISSING_SERVICE"};
    if(!strcmp(m,"delayed"))return (bl_probe_result){1,1,0,0,0,"IPC_TIMEOUT"};
    int32_t actual=o->operand*2-(!strcmp(m,"broken"));
    return (bl_probe_result){actual!=o->expected,1,1,actual,0,actual==o->expected?"FUNCTIONAL_RESPONSE_OK":"INVALID_RESPONSE"};
}
int bl_supervisor_cleanup(bl_supervisor *s){(void)s;return 0;}
