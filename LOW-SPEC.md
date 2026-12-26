# EduBridge: low-cost CPU experiments

Local prototype only. Run from the repository root with the existing Python
environment (Flask and requests). For model modes install llama-server
(tested build 9290) compiled for the target CPU. No network or API key is
needed after provisioning. The launcher does not download anything.
Open http://127.0.0.1:5050 after launch. Stop with Ctrl+C.

## Choose one

After [installing the dependencies](README.md#try-it-locally), activate the local environment with `source .venv/bin/activate`.

* First test for 4 GB: `python3 tools/low_spec.py --rules-only`.
  No model required. Examples, equation steps, mistake capture and directed
  hints; no generative conversation. Hints are not a full dialogue history.
* 8 GB candidate: `python3 tools/low_spec.py --chat --model models/google_gemma-4-E2B-it-Q4_K_M.gguf`.
  The hint button and common questions use rules. Other questions can use
  compact local chat with one prior exchange. Model explanations still need
  evaluation. The model never decides whether an equation step is correct.
* Experimental 4 GB selector: `python3 tools/low_spec.py`.
  Requires [Qwen3 0.6B Q4_0](https://huggingface.co/ggml-org/Qwen3-0.6B-GGUF/tree/main)
  in models/. Restricts output to a choice among five hint types. Misrouting
  remains possible. No generated math is displayed. Do not use for pilots yet.

Keep the original server.py entry point for the full prototype. Low-spec
mode skips video playback in the lesson flow, background AI summaries and
automatic Kolibri imports. No existing assets are deleted. For a reduced
install, omit content/ and unused model files; keep courses/ and web/vendor/.
Use synthetic learners only: shared-browser progress isolation is unfinished.

## Reproduce

```sh
python3 tools/test_engine.py
python3 tools/test_low_spec.py
MODEL=models/google_gemma-4-E2B-it-Q4_K_M.gguf
python3 tools/low_spec.py --bench --standard --model "$MODEL"
python3 tools/low_spec.py --bench --chat --model "$MODEL"
python3 tools/low_spec.py --bench
```

Apple M4 Pro, 24 GiB, two CPU inference threads, no GPU layers, one slot,
1024 context. The baseline uses the original prompt and default buffer settings
with the same thread/slot/context limits. The optimized run uses smaller
batches (64/32), Q8 KV, no weight repack, no RAM prompt cache or checkpoints,
and a compact prompt. The launcher sets idle sleep after 90 seconds.
See [llama.cpp server options](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md).

Single synthetic question: "Why is there an 8 next to x?" for 8x = 56.
Wall time from request to completed response, after readiness, temperature 0.

| Gemma 4 E2B Q4_K_M | Model process peak RSS | Prompt / generated tokens | Time |
| --- | ---: | ---: | ---: |
| Baseline | 5053.5 MiB | 587 / 97 | 16.43 s |
| Compact | 3647.4 MiB | 80 / 35 | 2.64 s |

This is not a throughput comparison: the amount of work changed. A separate
Flask test-client smoke run without a model peaked at 50.9 MiB. Qwen selector
peak was 614.3 MiB across five probes; three matched the expected category
before routing common phrases to rules. The [Gemma 3 1B Q4_K_M](https://huggingface.co/ggml-org/gemma-3-1b-it-GGUF/tree/main)
experiment used about 918 MiB for an earlier short prompt but incorrectly
identified subtraction as the inverse of multiplication. Both small weights
are excluded from normal chat launches by filename. Do not redistribute
model weights or curriculum assets without checking the applicable terms.

## Acceptance on actual x86 hardware

1. Record CPU model and supported instructions, storage type, RAM, kernel,
   browser and llama.cpp build. Verify the build runs on that CPU.
2. Disconnect networking. Start with a test profile and run all 26 answers.
   Check wrong steps, hint quality, missing media and a USB swap with fake data.
3. Run at least 30 minutes with a browser. Record free -m / vmstat 1, process
   RSS, sustained swap, cold startup and 20-turn median and p95 response time.
   Repeat after idle sleep. Do not add process RSS as a proxy for system usage.
4. Measure wall energy separately with a plug meter. Do not infer watts, cost,
   student outcomes or x86 latency from a Mac benchmark. No 4 GB or 8 GB
   hardware tier has been certified by these results.
