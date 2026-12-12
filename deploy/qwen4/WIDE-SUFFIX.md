## Opt-in 127-token suffix drafts

The RTX 3060 can verify one anchor and 127 suffix drafts in a single CUDA window. The separate 0.1.77 candidate is installed at `/home/agent/.local/lib/strata/qwen4-0.1.77-sm86-cuda12-wide127/strata`. `BUILD.json` records its source and binary digest; the bundle uses the installed 0.1.77 CUDA libraries. Production uses a separate 0.1.77 bundle with passive host waits and suffix drafting off.

Use `/home/agent/.config/strata/qwen4-wide127-trial.json` with the installed Python server for an isolated trial on `127.0.0.1:18112`. It uses separate conversation spill state and the existing model assets. Do not start it alongside production on the same GPU. At an idle boundary, run the trial under an outer deadline and a cleanup trap that stops the candidate before starting the unchanged `strata-qwen4.service` again. Keep the 100 W, 405-1500 MHz and 65 °C settings; abort on 72 °C, a new Xid, less than 960 MiB free VRAM or failed monitoring. Check the original LAN and HTTPS endpoints after restoring production.

Use the installed `qwen4-service-0.1.77/python/bin/python` and `terminal/serve/server.py` with `--engine strata --config /home/agent/.config/strata/qwen4-wide127-trial.json --host 127.0.0.1 --port 18112 --no-api-key --offline --strict-model`. Set `PYTHONPATH` to the bundle's `terminal` directory and `STRATA_YIELDS_MAX=64` as for the production launcher. Keep scratch, caches and spill separate from production. The Python server's argument builder was checked with this profile; the copy trials used the native batch protocol. The trial HTTP endpoint has not been qualified.

The profile keeps `parallel: 2`, DFlash2 confidence 0.5 and `--spec 6 --mtp-max-t 6` (at most five DFlash2 proposals before confidence and row limits). `--suffix-draft 6` sets the match threshold. `STRATA_SUFFIX_V2=1` enables the index that reached the wide rungs; the released index on this card stalled at 23 drafts on the shorter copy. `STRATA_BATCH_SUFFIX_ADAPTIVE=1` enables the controller. `STRATA_BATCH_SUFFIX_ROWS=128` is the row limit; use `32` for a same-binary control. Above 31 drafts requires a single active request and no prompt read in progress. The two wider rungs require at least 16 and 32 matching tokens respectively. Feedback uses the suffix prefix actually committed, with no credit for DFlash2 catch-up. `STRATA_BATCH_SUFFIX_TRACE=1` reports each suffix offer and accepted prefix; `BDONE` merges both draft sources.

### Copy measurements, 11 December 2026

One greedy 96-entry Python rename used the same binary and weights at both ceilings. Both arms preserved the expected code and emitted 2,555 tokens; token IDs were not compared. Decode excludes the first token. The 128-row arm ran first.

| Row ceiling | Decode tok/s | Peak GPU | Minimum free VRAM |
|---|---:|---:|---:|
| 32 | 256.21 | 58 °C | 1,960 MiB |
| 128 | 227.48 | 55 °C | 1,334 MiB |

The wide arm was 11.2% slower despite 18 full 127-token proposals and one with 95 accepted. CPU-routed entries rose from 9.8% to 18.2%, while summed CPU-expert time was about 3.0 s in both arms. The routing shares and per-window timings describe that pair; they do not isolate the cause of the slowdown. The final installed binary repeated the wide result (18 full and one partial, 1,334 MiB minimum free, 50 °C peak), with no new Xid. A shorter copy with the released index passed at both ceilings and took about 14.2 s each, but never reached 31 drafts. The host policy and layout tests passed under UBSan at 8 and 128 rows.

These runs cover single-active copying with two configured slots, including one partial 127-token commit. Held-out tool sessions, concurrent isolation, long-context reuse and CPU/heap profiling belong to a separate promotion test.

### Rebuild

Use `scripts/with-qwen4-env.sh` to resolve project scratch. Configure `engine/` with Ninja, Release, CUDA 12.8, `-DCMAKE_CUDA_ARCHITECTURES=86-real`, `-DSTRATA_ENABLE_CUDA=ON`, `-DSTRATA_GEOMETRY=q4_lite`, `-DSTRATA_WINDOW_MAX_T=128`, `-DSTRATA_NATIVE_EXPERTS=ON`, `-DSTRATA_Q6K_EXPERTS=ON`, `-DSTRATA_PORTABLE=OFF` and `-DSTRATA_BUILD_HY4_FLASH=OFF`, and build target `strata`. The 128-row option requires the CUDA q4-lite geometry (eight routed experts per row); the default build width is unchanged.
