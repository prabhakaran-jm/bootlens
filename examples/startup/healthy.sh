#!/bin/sh
# Controlled BootLens fixture; do not execute as a host shell script.
/proc/boot/bl-config healthy &
# bootlens:ready config
/proc/boot/bl-worker healthy &
# bootlens:ready worker
