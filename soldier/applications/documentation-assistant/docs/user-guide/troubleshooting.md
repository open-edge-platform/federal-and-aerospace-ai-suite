# Troubleshooting

Start with `make check` (host) and the **Prerequisites** page (live checks). Each failed check
has a fix hint.

| Symptom | Cause | Fix |
|---|---|---|
| `make run`: "prerequisites not met" | A blocking check fails | `make check` shows which one and how to fix it |
| Header shows "Starting" for minutes | chatqna-core loads and compiles the models | Wait; `make prereq` compiles the models for the configured devices, but a model moved to another device compiles on its first start there. `make logs` shows progress |
| Questions wait with "indexing <manual>" | A manual is being indexed; chatqna-core answers after it | Wait for the estimate; index large manuals before a session |
| Answer is always "Not found in the loaded manuals" | No indexed documents, question not in English, or `MIN_RELEVANCE` too high | Check the Library; ask in English; calibrate `MIN_RELEVANCE` with `make benchmark` |
| Upload rejected `no_text_layer` | Scanned PDF without text | OCR is not supported; use a PDF with a text layer |
| Upload fails at ~260 MB with `file_too_large` | Web server body limit | Split the manual or raise both limits (Settings and `config/nginx/nginx.conf`) |
| Settings "Apply" ends in "failed" | New configuration did not start (for example a device not available) | The previous configuration is restored; see `docker logs doc-assistant-chatqna` |
| GPU devices are disabled in Settings | No Intel render node or no render group access | Install the `xe`/`i915` driver; `make prereq` records the render group in `.env` |
| NPU shows "not present" in Settings | No `/dev/accel` node with the `intel_vpu` driver, or no render group access | Use a kernel with the `intel_vpu` driver (Ubuntu 24.04 HWE); `make check` reports it |
| NPU shows "not installed" for an LLM in Settings | The NPU export (`<model>/npu/`) is missing from the model cache | Run `make prereq` on a machine with the NPU |
| `make check` or Prerequisites warns "Default model placement": not present | A `DEFAULT_*_DEVICE` value in `.env` names a device this machine does not have (for example `.env` copied from another machine) | Delete the `DEFAULT_*_DEVICE` lines from `.env` and re-run `make prereq` to detect the devices again |
| Prerequisites warns "selected but not seen" under "OpenVINO devices seen by chatqna-core" | The device node or driver is missing inside the container | Check the GPU/NPU driver with `make check`, or pick another device for that stage in Settings |
| Answers or indexing fail with `ZE_RESULT_ERROR_UNKNOWN`, then `ZE_RESULT_ERROR_DEVICE_LOST` | NPU MMU translation fault (Panther Lake). The NPU stays unusable for chatqna-core until it restarts | `journalctl -k \| grep intel_vpu` shows `MMU EVTQ 0x10 Translation fault`. Restart chatqna-core (`make restart`, or **Apply** in Settings). If it happens again, select GPU or CPU for that stage in Settings, or set `DEFAULT_*_DEVICE` in `.env` |
| Metrics panel shows "n/a" for power, frequency, temperature | No RAPL/hwmon access (VMs, some kernels) | Expected in VMs. metrics-manager logs "rapl is not initialized" for each sample; this is harmless |
| "Connection to the backend lost" | Backend restarted, or the network changed | The UI reconnects on its own; `make logs` |
| `make prereq` fails at model download | No network or proxy not set | Set `https_proxy` and re-run; completed models are kept |
| Provenance check fails | A blocked model family is in the cache, image or config | Remove it (`make clean` removes the cache) and use an approved model |
