cmd_/home/bpq/src/kernel_mode/modules.order := {   echo /home/bpq/src/kernel_mode/tcp_metric.ko; :; } | awk '!x[$$0]++' - > /home/bpq/src/kernel_mode/modules.order
