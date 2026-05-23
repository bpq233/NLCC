# Makefile

CLANG ?= clang
CC ?= gcc
BPFTOOL ?= bpftool

ARCH := $(shell uname -m | sed 's/x86_64/x86/' | sed 's/aarch64/arm64/')

BPF_CFLAGS := -g -O2 -target bpf -D__TARGET_ARCH_$(ARCH) -I.
USER_CFLAGS := -g -O2 -Wall -I.
USER_LDFLAGS := -lbpf -lelf -lz

all: tcp_metrics

vmlinux.h:
	$(BPFTOOL) btf dump file /sys/kernel/btf/vmlinux format c > vmlinux.h

tcp_metrics.bpf.o: tcp_metrics.bpf.c vmlinux.h
	$(CLANG) $(BPF_CFLAGS) -c $< -o $@

tcp_metrics.skel.h: tcp_metrics.bpf.o
	$(BPFTOOL) gen skeleton $< > $@

tcp_metrics: tcp_metrics.c tcp_metrics.skel.h
	$(CC) $(USER_CFLAGS) $< -o $@ $(USER_LDFLAGS)

clean:
	rm -f tcp_metrics tcp_metrics.bpf.o tcp_metrics.skel.h vmlinux.h

# sudo apt install -y     clang     llvm     libbpf-dev     libelf-dev     zlib1g-dev     make     gcc     linux-tools-common     linux-tools-generic linux-tools-$(uname -r)   linux-cloud-tools-$(uname -r)

