# Model serving

`config/llama-swap.yaml` defines the available models and their lifecycle groups.
`scripts/serve-*.sh` launchers contain runtime arguments. Clients use the stable model
IDs below; weights and runtime caches live outside the repository.

## Runtime layout

The chat, coder, and reranker launchers share the digest-pinned
`vllm/vllm-openai:qwen4` release image through `scripts/run-vllm.sh`.
This build supplies Qwen4's architecture, tokenizer, and parsers, plus the
WSL buffer-copy fallback needed by the newer model runner. Docker with NVIDIA
Container Toolkit is required. Qwen-Image uses its own runtime and is independent
of vLLM. Model downloads require the upstream repository's access and license terms.

The 27B launcher loads an immutable snapshot under `../models/hf/hub`. Download
that revision using the same OS user's Hugging Face credentials before startup;
its repository and revision are in `scripts/serve-qwen-27b.sh`. Qwen4 also loads
an immutable local snapshot. Prepare its runtime and weights before startup:

```bash
docker pull vllm/vllm-openai@sha256:5db74326d369be645e368454e81e0fd46e5bc0b383996254838bd776ebcd88ae
hf download dealignai/Qwen4-35B-A3B-UNCENSORED-NVFP4 \
  --revision d5c7e9e04dd78be803bea6836f82159aa1dc822e \
  --cache-dir ../models/hf/hub
```

The pinned image targets Linux amd64. All vLLM workers mount the model cache
read-only and run offline, with compilation/tokenizer caches in
`../models/vllm-runtime-cache`. Install the Hugging Face CLI (`hf`) and download
the reranker snapshot before startup too:

```bash
hf download BAAI/bge-reranker-v2-m3 \
  --revision 953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e --cache-dir ../models/hf/hub
```

Docker workers run as the invoking user. The router stops their named containers
explicitly before releasing a model's GPU memory. On WSL, refresh the NVIDIA
CDI specification after a Windows driver update if it references missing driver
files; see [NVIDIA's CDI documentation](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/cdi-support.html).

`PRIMARY_GPU` selects the main device (default `0`). `SECONDARY_GPU` selects the
audio/reranker device and must be set explicitly. Model memory budgets and
context limits are part of the supplied profile, not hardware detection; adjust
them together when adapting the profile to a different GPU capacity.

## Workers

| Model ID | Group | Lifetime |
| --- | --- | --- |
| `qwen4-35B-A3B-NVFP4` | `cuda0_main` | Persistent; startup default |
| `qwen3.8-27B-FP8` | `cuda0_main` | Swaps with other main chat models |
| `qwen-image-2.1` | `cuda0_image` | Persistent; preloaded with no idle timeout |
| `bge-reranker-v2-m3` | `cuda1_reranker` | Persistent reranker |

Only one worker in each swappable group runs at a time. Other groups coexist
when memory permits. Group names are stable identifiers; device selection comes
from launcher settings. On a single GPU, reduce the model set or budgets before
assigning both primary and secondary workloads to it.

The chat workers enable automatic tool choice and reasoning parsers. The supplied
profile disables the coder to leave headroom for Qwen4 and the image worker's
24 GiB allocation budget. Its optional launcher remains available and works with
the shared runtime; enabling it requires restoring its router entry/group and
rebalancing memory budgets. Download its `Qwen/Qwen2.5-Coder-7B` snapshot at
revision `0396a76181e127dfc13e5c5ec48a8cee09938b02` first. Its served model ID is
`qwen-coder-7B`. Autocomplete clients use
`POST /v1/completions` with a raw FIM prompt:

```text
<|fim_prefix|>code before cursor<|fim_suffix|>code after cursor<|fim_middle|>
```

The base checkpoint is trained for code completion. Configure editor autocomplete
to send completion requests rather than `POST /v1/chat/completions`, and stop or
trim generated text at the existing suffix. The launcher keeps
the 8K context limit and two concurrent sequences. It reserves 1 GiB of KV cache
explicitly so automatic profiling does not miscount memory used by other
resident GPU workers. This overrides automatic cache sizing from
`gpu-memory-utilization`; account for the weights and runtime overhead separately.

For Continue's OpenAI-compatible provider, keep the coder in the autocomplete
role and explicitly select the completions endpoint. Its Qwen coder template
formats the prefix, suffix, and any retrieved code context:

```yaml
models:
  - name: Qwen Coder 7B Base
    provider: openai
    model: qwen-coder-7B
    apiBase: http://localhost:8080/v1
    useLegacyCompletionsEndpoint: true
    roles:
      - autocomplete
```

The reranker uses vLLM's pooling runner, exposed through
`POST /upstream/bge-reranker-v2-m3/v1/score`.

The coder uses the shared runtime's newer runner, including its explicit
host-to-device copy fallback when WSL does not support pinned host memory.

The pinned [DealignAI uncensored checkpoint](https://huggingface.co/dealignai/Qwen4-35B-A3B-UNCENSORED-NVFP4)
uses ModelOpt GPTQ-NVFP4 routed experts and FP8 n-gram embeddings, while
retaining attention, vision, and MTP at BF16 precision. It loads with
`--quantization modelopt_mixed`.

Qwen4 uses its native tokenizer and `qwen4` reasoning/tool parsers, with MTP
drafting three tokens. It keeps the 256K context limit and two concurrent
sequences. The supplied profile keeps the FP8 n-gram embeddings on the GPU
(`engram_config.cpu_offload=false`) and explicitly allocates 8 GiB of KV cache.
This overrides automatic cache sizing from `gpu-memory-utilization`, avoiding
WSL's miscounting of other resident workers as model overhead. Budget roughly
47 GB for weights including embeddings, plus that cache and runtime overhead.
The NVFP4 KV cache and FP8 attention indexer follow the
[official vLLM recipe](https://recipes.vllm.ai/Qwen/Qwen4-35B-A3B).
Use a GPU/runtime combination supporting these formats and leave room for
the persistent image worker, including its generation-time allocations.
The old Qwen3.6 chat template and
sampling overrides do not apply to Qwen4.

Qwen4 replaces Qwen3.6 in `cuda0_main`; loading it unloads Qwen3.8 and vice
versa. Its explicit Docker stop command releases the container and GPU memory
when llama-swap switches models. API clients should use `qwen4-35B-A3B-NVFP4`.

## Startup and routing

`start-ai.sh` loads `.env`, starts llama-swap on `[::1]:8080`, and warms workers.
It keeps an already running main chat model; otherwise it loads the 35B model.
The image preload selects Qwen-Image. Cold compilation can take several minutes;
`healthCheckTimeout: 900` allows for it.

The UI is at `http://localhost:8080/ui`. Stack helpers choose only ready models
from `/running`; they do not select an unloaded chat model from `/v1/models`.
Memory extraction follows the largest loaded non-coder chat model.

Native model workers bind to `127.0.0.2`, while the router uses IPv6 loopback.
Configure private relays or an HTTPS proxy for remote/container clients; see
[setup](setup.md). Keep raw inference and management routes private.

## Images

See [Qwen-Image](qwen-image-2.1.md) for the pinned installer and API examples.
Qwen-Image stays resident in its persistent group. FLUX is no longer configured
in llama-swap. Weight licenses and runtime licenses are separate.
