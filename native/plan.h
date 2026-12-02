#ifndef BOOTLENS_PLAN_H
#define BOOTLENS_PLAN_H
#include "supervisor.h"
#include <stddef.h>
#define BL_PLAN_CAP 1024u
#define BL_PLAN_SERVICES 2u
#define BL_PLAN_OPS 4u
/* Wire IDs 0=config, 1=worker. No executable names in the wire. */
typedef struct { unsigned present, required, requires; int32_t operand, expected; uint32_t discovery_ms, ipc_ms; } bl_plan_service;
typedef struct { char kind; unsigned service, mode, source, first, last; } bl_plan_op;
typedef struct { uint32_t timeout_ms; unsigned count; bl_plan_service services[2]; bl_plan_op ops[4]; } bl_plan;
typedef enum { BL_LAUNCH, BL_CHANNEL, BL_READINESS, BL_BLOCKED, BL_ORDER, BL_ERROR } bl_plan_event_kind;
typedef struct { bl_plan_event_kind kind; unsigned op_index; int service, prerequisite; int32_t expected; bl_probe_result result; } bl_plan_event;
typedef int (*bl_plan_emit)(void *, const bl_plan_event *);
typedef struct { int code, cleanup_failed; unsigned order_violations, launched, blocked, probed; } bl_plan_result;
int bl_plan_parse(const char *, size_t, bl_plan *);
int bl_plan_validate(const bl_plan *);
/* Paths supplied by trusted caller only, not parsed input. NULL selects IFS paths. */
bl_plan_result bl_plan_execute(const bl_plan *, const char *const paths[3], const volatile sig_atomic_t *, bl_plan_emit, void *);
#endif
