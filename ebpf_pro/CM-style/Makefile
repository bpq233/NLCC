CLANG ?= clang
CC ?= gcc
BPFTOOL ?= bpftool
ARCH ?= x86

BPF_CFLAGS := -g -O2 -target bpf -D__TARGET_ARCH_$(ARCH) -I.
USER_CFLAGS := -O2 -g -Wall -I.

LIBBPF_CFLAGS := $(shell pkg-config --cflags libbpf 2>/dev/null)
LIBBPF_LIBS := $(shell pkg-config --libs libbpf 2>/dev/null)

ifeq ($(LIBBPF_LIBS),)
LIBBPF_LIBS := -lbpf
endif

all: cm_controller

vmlinux.h:
	sudo bpftool btf dump file /sys/kernel/btf/vmlinux format c > vmlinux.h

tcp_cm.bpf.o: tcp_cm.bpf.c vmlinux.h
	$(CLANG) $(BPF_CFLAGS) -c tcp_cm.bpf.c -o tcp_cm.bpf.o

tcp_cm.skel.h: tcp_cm.bpf.o
	$(BPFTOOL) gen skeleton tcp_cm.bpf.o > tcp_cm.skel.h

cm_controller: cm_controller.c tcp_cm.skel.h
	$(CC) $(USER_CFLAGS) $(LIBBPF_CFLAGS) cm_controller.c -o cm_controller $(LIBBPF_LIBS) -lelf -lz

clean:
	rm -f tcp_cm.bpf.o tcp_cm.skel.h cm_controller

.PHONY: all clean