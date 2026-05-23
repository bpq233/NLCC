# Makefile
# obj-m += bbr_adapt.o

# KDIR := /lib/modules/$(shell uname -r)/build
# PWD := $(shell pwd)

# default:
# 	$(MAKE) -C $(KDIR) M=$(PWD) modules

# clean:
# 	$(MAKE) -C $(KDIR) M=$(PWD) clean


obj-m += tcp_metric.o

KDIR := /lib/modules/$(shell uname -r)/build
PWD := $(shell pwd)

default:
	$(MAKE) -C $(KDIR) M=$(PWD) modules

clean:
	$(MAKE) -C $(KDIR) M=$(PWD) clean
