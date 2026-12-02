# Opt-in host entry points; artifacts always go to a fresh external directory.
.PHONY: all build integration host-protocol
all: build
build:
	python3 ../scripts/native_harness.py build
integration:
	python3 ../scripts/native_harness.py integration
host-protocol:
	python3 ../scripts/native_harness.py host-protocol

.PHONY: checkpoint
checkpoint:
	python3 ../scripts/native_checkpoint.py
