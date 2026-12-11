# Standalone Strata service (0.1.77, sm_86, DFlash2)

`systemctl --user restart strata-qwen4` starts the installed Python server with `/home/agent/.config/strata/qwen4.json`. Nothing is loaded from `/workspace`. The launcher refuses to start unless the GPU power limit is 100 W; it does not set it. `strata-qwen4-gpu-recovery.service` reapplies 100 W, 405–1500 MHz and the 65 °C target at boot. The 1500 MHz ceiling (raised from 1200 on 8 December) gave about 17% faster decode with more thermal margin than 1800 MHz (+19%, 70 °C sustained). The 1200 MHz ceiling dated from 14 October 2026, when it was lowered from 1500 MHz as one of several mitigations for repeated Xid 79 bus-loss faults (GSP firmware off and a larger VRAM reserve were the others). Faults continued after the cut, the last recorded on 8 November, so the ceiling was not shown to be protective, and their cause (most likely PCIe or power delivery under load) is unknown. At 1500 MHz the card now reaches the 100 W limit instead of drawing about 78 W. If a bus-loss fault recurs, return to 1200 MHz first: `sudo nvidia-smi -lgc 405,1200` and restore `/usr/local/libexec/strata-qwen4-gpu-recovery.before-120w-1800`. 

- Service bundle: `/home/agent/.local/lib/strata/qwen4-service-0.1.77`.
- Native engine: `/home/agent/.local/lib/strata/qwen4-0.1.77-sm86-cuda12`, source-built from branch `qwen4-077-sm86` (`4baf17e03`), with its own CUDA 12.8 runtime libraries.
- Drafter: DFlash2 (RadixArk, Apache-2.0) at `/home/agent/.local/share/strata-qwen4/dflash2/`, confidence 0.5 via `user_args`.
- Model assets: `/home/agent/.local/share/strata-qwen4/model`. State: `/home/agent/.local/state/strata-qwen4`. Cache: `/home/agent/.cache/strata/qwen4`.
- Settings: 262144 context, int8 KV with 32768 resident cells, prefill 2048, 2048 MiB reserve, PCIe 0.25, 1 ms spin, six #8778 switches on.
- Two sessions: `parallel: 2` (engine `--batch 2`, one DFlash2 drafter per slot). `serve.sh` exports `STRATA_YIELDS_MAX=64`, read by the patched `terminal/serve/server.py` (local commit `8d71e4500`), so a long prompt read keeps giving way to a shorter waiting request instead of only twice. The server reads this variable; the config's `env` reaches only the engine.

Against 0.1.75.1 with MTP, median paired decode rose 15.75% and long-prompt reading about 44%. Details: `/workspace/reports/strata/qwen4-077-dflash2-20261208.md`.

Two sessions cost a single session about 12% of decode speed (the slots take 1.54 GiB from the expert cache). In return, a second session's reply starts within about 2.5 s even during a 131K-token read, streams pause for at most about 1.7 s, and the long read takes about 1.2 times as long.

See [the separate wide-suffix trial profile](WIDE-SUFFIX.md) for the experimental 128-row engine. It does not change this deployment.

## Return to one request at a time

At an idle boundary, install the queued config and restart; the server patch and `STRATA_YIELDS_MAX` are inert without slots. To restore the unpatched files too, use the `.before-parallel2` copies.

```sh
install -m 600 ~/.config/strata/qwen4-engine-0.1.77-dflash2.json ~/.config/strata/qwen4.json
# optional: cp -p $root/serve.sh.before-parallel2 $root/serve.sh; cp -p $root/terminal/serve/server.py.before-parallel2 $root/terminal/serve/server.py
systemctl --user restart strata-qwen4
```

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

To return to 0.1.77, install `qwen4-engine-0.1.77-dflash2-parallel2.json` (or the queued `qwen4-engine-0.1.77-dflash2.json`) and `strata-qwen4.service.0.1.77` the same way.

## Permanent settings

- `/home/agent/.config/strata/qwen4.json`: engine, DFlash2 drafter, prefill 2048, decode switches and `parallel: 2` (snapshot `qwen4-engine-0.1.77-dflash2-parallel2.json`; queued: `qwen4-engine-0.1.77-dflash2.json`).
- `serve.sh` (`STRATA_YIELDS_MAX=64`) and `terminal/serve/server.py` (the `STRATA_YIELDS_MAX` patch) in this bundle.
- `/home/agent/.config/systemd/user/strata-qwen4.service`: enabled, user lingering on, starts this bundle.
- `/etc/systemd/system/strata-qwen4-gpu-recovery.service` and `/usr/local/libexec/strata-qwen4-gpu-recovery`: enabled, run before the user session at boot and apply 100 W, 405–1500 MHz and 65 °C. This is permanent, not a temporary safeguard.
- `/etc/modprobe.d/strata-nvidia-gsp.conf`: GSP firmware off.

A versioned copy is in `deploy/qwen4/` on local branch `qwen4-077-sm86` of `/workspace/worktrees/strata-qwen4-077`.
