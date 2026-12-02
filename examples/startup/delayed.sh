#!/bin/sh
# Controlled faulty fixture. Do not execute as a host script.
/proc/boot/bl-config delayed &
# bootlens:ready config
/proc/boot/bl-worker healthy &
# bootlens:ready worker
