#!/bin/sh
# Deliberate wrong order. Do not execute as a host script.
/proc/boot/bl-config healthy &
/proc/boot/bl-worker healthy &
# bootlens:ready config
# bootlens:ready worker
