import hashlib
import json
import _thread
import threading
import time
from importlib.metadata import version
from pathlib import Path

import yaml


def config(path):
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    return json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def records(path):
    with Path(path).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def unique(rows):
    ids = [r["id"] for r in rows]
    if not rows or len(ids) != len(set(ids)):
        raise ValueError("Expected a nonempty manifest with unique ids")
    return rows


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_jsonl(path, rows):
    with Path(path).open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


class BoardMeter:
    """Poll the entire board from before loading until after the last synchronization."""

    def __init__(self, settings):
        import pynvml as nv
        import torch

        nv.nvmlInit()
        if nv.nvmlDeviceGetCount() != 1 or torch.cuda.device_count() != 1:
            raise RuntimeError("This configuration measures one physical NVIDIA board")
        self.handle = nv.nvmlDeviceGetHandleByIndex(0)
        self.nv = nv
        self.limit = settings["board_limit_bytes"]
        self.poll = settings["nvml_poll_seconds"]
        self.idle = self.used()
        self.peak = self.idle
        self.error = None
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.started = time.perf_counter()
        props = torch.cuda.get_device_properties(0)
        if (props.major, props.minor) != (12, 0) or not torch.cuda.is_bf16_supported():
            raise RuntimeError("The verified profile requires sm_120 and BF16")
        self.allocator_cap = min(props.total_memory, self.limit - self.idle - settings["external_headroom_bytes"])
        if self.allocator_cap <= 0:
            raise RuntimeError("Insufficient free board budget")
        torch.cuda.set_per_process_memory_fraction(self.allocator_cap / props.total_memory, 0)
        self.worker = threading.Thread(target=self.watch, daemon=True)
        self.worker.start()

    def used(self):
        return self.nv.nvmlDeviceGetMemoryInfo(self.handle).used

    def sample(self):
        value = self.used()
        with self.lock:
            self.peak = max(self.peak, value)

    def watch(self):
        try:
            while not self.stop.wait(self.poll):
                self.sample()
                if self.peak > self.limit:
                    # Interrupt a long generation at the next Python dispatch; its
                    # incomplete row cannot be committed as a valid answer.
                    _thread.interrupt_main()
                    return
        except Exception as exc:
            self.error = exc

    def check(self):
        if self.error:
            raise RuntimeError("NVML sampling failed") from self.error
        self.sample()
        if self.peak > self.limit:
            raise MemoryError("Whole-board NVML limit exceeded")

    def finish(self):
        import torch

        torch.cuda.synchronize()
        self.stop.set()
        self.worker.join()
        self.peak = max(self.peak, self.used())
        self.check()
        packages = ["torch", "transformers", "bitsandbytes", "peft", "trl", "liger-kernel", "triton"]
        return {
            "gpu": torch.cuda.get_device_name(), "driver": self.nv.nvmlSystemGetDriverVersion(),
            "cuda": torch.version.cuda, "packages": {p: version(p) for p in packages},
            "idle_board_bytes": self.idle, "sampled_peak_board_bytes": self.peak,
            "limit_bytes": self.limit, "poll_seconds": self.poll,
            "allocator_cap_bytes": self.allocator_cap,
            "peak_allocated_bytes": torch.cuda.max_memory_allocated(),
            "peak_reserved_bytes": torch.cuda.max_memory_reserved(),
            "wall_seconds_after_import": round(time.perf_counter() - self.started, 3),
        }


def load_model(cfg, adapter=None, training=False):
    import torch
    from peft import LoraConfig, PeftModel, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    local = Path(cfg["model"]["local"])
    if not (local / "model.safetensors.index.json").is_file():
        raise FileNotFoundError(f"Download the pinned weights to {local} first (README)")
    tok = AutoTokenizer.from_pretrained(local, local_files_only=True)
    quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                               bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.bfloat16)
    model = AutoModelForCausalLM.from_pretrained(local, quantization_config=quant,
                dtype=torch.bfloat16, device_map={"": 0}, attn_implementation="sdpa", local_files_only=True)
    if training:
        model.config.use_cache = False
        model = prepare_model_for_kbit_training(model, gradient_checkpointing_kwargs={"use_reentrant": False})
        # PEFT upcasts this frozen, tied 311M-parameter embedding. Restore its storage dtype.
        model.get_input_embeddings().to(dtype=torch.bfloat16)
    if adapter:
        model = PeftModel.from_pretrained(model, adapter, is_trainable=training)
    elif training:
        t = cfg["train"]
        lora = LoraConfig(r=t["lora_rank"], lora_alpha=t["lora_alpha"], target_modules=t["target_modules"],
                          lora_dropout=0.0, bias="none", task_type="CAUSAL_LM")
        model = get_peft_model(model, lora)
    if training:
        from trl.trainer.utils import disable_dropout_in_model
        disable_dropout_in_model(model)
        model.train()
    else:
        model.eval()
    return model, tok
