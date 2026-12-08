# Standalone Strata service (0.1.77, sm_86, DFlash2)

`systemctl --user restart strata-qwen4` starts the installed Python server with `/home/agent/.config/strata/qwen4.json`. Nothing is loaded from `/workspace`. The launcher refuses to start unless the GPU power limit is 100 W; it does not set it. `strata-qwen4-gpu-recovery.service` reapplies 100 W, 405–1500 MHz and the 65 °C target at boot. The 1500 MHz ceiling (raised from 1200 on 8 December) gave about 17% faster decode with more thermal margin than 1800 MHz (+19%, 70 °C sustained). The 1200 MHz ceiling dated from 14 October 2026, when it was lowered from 1500 MHz as one of several mitigations for repeated Xid 79 bus-loss faults (GSP firmware off and a larger VRAM reserve were the others). Faults continued after the cut, the last recorded on 8 November, so the ceiling was not shown to be protective, and their cause (most likely PCIe or power delivery under load) is unknown. At 1500 MHz the card now reaches the 100 W limit instead of drawing about 78 W. If a bus-loss fault recurs, return to 1200 MHz first: `sudo nvidia-smi -lgc 405,1200` and restore `/usr/local/libexec/strata-qwen4-gpu-recovery.before-120w-1800`. 

- Service bundle: `/home/agent/.local/lib/strata/qwen4-service-0.1.77`.
- Native engine: `/home/agent/.local/lib/strata/qwen4-0.1.77-sm86-cuda12`, source-built from branch `qwen4-077-sm86` (`4baf17e03`), with its own CUDA 12.8 runtime libraries.
- Drafter: DFlash2 (RadixArk, Apache-2.0) at `/home/agent/.local/share/strata-qwen4/dflash2/`, confidence 0.5 via `user_args`.
- Model assets: `/home/agent/.local/share/strata-qwen4/model`. State: `/home/agent/.local/state/strata-qwen4`. Cache: `/home/agent/.cache/strata/qwen4`.
- Settings: 262144 context, int8 KV with 32768 resident cells, prefill 2048, 2048 MiB reserve, PCIe 0.25, 1 ms spin, six #8778 switches on.

Against 0.1.75.1 with MTP, median paired decode rose 15.75% and long-prompt reading about 44%. Details: `/workspace/reports/strata/qwen4-077-dflash2-20261208.md`.

## Roll back to 0.1.75.1 with MTP

At an idle boundary:

```sh
systemctl --user stop strata-qwen4
install -m 600 ~/.config/strata/qwen4-engine-0.1.75.1-mtp.json ~/.config/strata/qwen4.json
install -m 644 ~/.config/systemd/user/strata-qwen4.service.before-0.1.77 ~/.config/systemd/user/strata-qwen4.service
systemctl --user daemon-reload
systemctl --user start strata-qwen4
curl --fail http://192.168.1.208:8112/health
```

To return to 0.1.77, install `qwen4-engine-0.1.77-dflash2.json` and `strata-qwen4.service.0.1.77` the same way.

## Permanent settings

- `/home/agent/.config/strata/qwen4.json`: engine, DFlash2 drafter, prefill 2048 and decode switches (snapshot `qwen4-engine-0.1.77-dflash2.json`).
- `/home/agent/.config/systemd/user/strata-qwen4.service`: enabled, user lingering on, starts this bundle.
- `/etc/systemd/system/strata-qwen4-gpu-recovery.service` and `/usr/local/libexec/strata-qwen4-gpu-recovery`: enabled, run before the user session at boot and apply 100 W, 405–1500 MHz and 65 °C. This is permanent, not a temporary safeguard.
- `/etc/modprobe.d/strata-nvidia-gsp.conf`: GSP firmware off.

A versioned copy is in `deploy/qwen4/` on local branch `qwen4-077-sm86` of `/workspace/worktrees/strata-qwen4-077`.
