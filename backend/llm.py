"""Unified LLM gateway: Gemini API primary with automatic lazy-loaded local Qwen fallback."""

from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass
from typing import Any, Callable

from .config import Settings, settings as default_settings

logger = logging.getLogger(__name__)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


@dataclass
class LLMResult:
    text: str
    model_used: str
    fallback_used: bool = False
    error_reason: str | None = None


def extract_json_payload(text: str) -> Any:
    """Best-effort extraction of a JSON object or array from an LLM response."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Empty LLM response; cannot parse JSON.")

    candidates: list[str] = [raw]
    for match in _JSON_FENCE_RE.finditer(raw):
        candidates.insert(0, match.group(1).strip())

    # Slice between outermost braces/brackets as fallback.
    first_obj = raw.find("{")
    last_obj = raw.rfind("}")
    if first_obj != -1 and last_obj > first_obj:
        candidates.append(raw[first_obj : last_obj + 1])

    first_arr = raw.find("[")
    last_arr = raw.rfind("]")
    if first_arr != -1 and last_arr > first_arr:
        candidates.append(raw[first_arr : last_arr + 1])

    last_error: Exception | None = None
    for candidate in candidates:
        cleaned = candidate.strip()
        if not cleaned:
            continue
        for attempt in (cleaned, _TRAILING_COMMA_RE.sub(r"\1", cleaned)):
            try:
                return json.loads(attempt)
            except json.JSONDecodeError as exc:
                last_error = exc
    raise ValueError(f"Failed to parse JSON from LLM output: {last_error}")


def _truncate_for_qwen(text: str, max_chars: int) -> str:
    """Keep prompt compact for 6GB VRAM GPUs by preserving head and tail context."""
    if len(text) <= max_chars:
        return text
    head_len = int(max_chars * 0.7)
    tail_len = max(0, max_chars - head_len - 40)
    return text[:head_len].rstrip() + "\n\n[...trimmed for local VRAM budget...]\n\n" + text[-tail_len:].lstrip()


class LLMGateway:
    """Routes LLM prompts to Gemini API first, falling back to local Qwen on failure."""

    def __init__(
        self,
        cfg: Settings | None = None,
        *,
        gemini_caller: Callable[[str, str, float, int], str] | None = None,
        local_caller: Callable[[str, str, float, int], str] | None = None,
    ) -> None:
        self.cfg = cfg or default_settings
        self._gemini_caller = gemini_caller
        self._local_caller = local_caller

        self._qwen_lock = threading.Lock()
        self._qwen_tokenizer: Any | None = None
        self._qwen_model: Any | None = None
        self._qwen_device: str = "cpu"

    @property
    def gemini_label(self) -> str:
        return f"Gemini ({self.cfg.gemini_model})"

    @property
    def qwen_label(self) -> str:
        return "Qwen Local"

    def _call_gemini(
        self,
        prompt: str,
        system_prompt: str,
        temperature: float,
        max_output_tokens: int,
    ) -> str:
        if self._gemini_caller is not None:
            return self._gemini_caller(prompt, system_prompt, temperature, max_output_tokens)

        if not self.cfg.has_gemini_key:
            raise RuntimeError("GOOGLE_API_KEY is not configured.")

        from google import genai
        from google.genai import types

        client = genai.Client(api_key=self.cfg.google_api_key)
        config_kwargs: dict[str, Any] = {
            "temperature": temperature,
            "max_output_tokens": max_output_tokens,
        }
        if system_prompt.strip():
            config_kwargs["system_instruction"] = system_prompt.strip()

        response = client.models.generate_content(
            model=self.cfg.gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        text = getattr(response, "text", None)
        if not text:
            # Handle multipart responses defensively.
            parts: list[str] = []
            for cand in getattr(response, "candidates", None) or []:
                content = getattr(cand, "content", None)
                for part in getattr(content, "parts", None) or []:
                    part_text = getattr(part, "text", None)
                    if part_text:
                        parts.append(part_text)
            text = "\n".join(parts).strip()
        if not text:
            raise RuntimeError("Gemini returned an empty response.")
        return text.strip()

    def _load_qwen_locked(self) -> None:
        if self._qwen_model is not None and self._qwen_tokenizer is not None:
            return
        if not self.cfg.has_local_qwen:
            raise FileNotFoundError(
                f"Local Qwen model directory not found or missing config.json: {self.cfg.local_qwen_path}"
            )

        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        model_path = self.cfg.local_qwen_path
        use_cuda = torch.cuda.is_available()
        device = "cuda" if use_cuda else "cpu"
        dtype = torch.bfloat16 if (use_cuda and torch.cuda.is_bf16_supported()) else (torch.float16 if use_cuda else torch.float32)

        logger.info("Loading local Qwen model from %s on %s (%s)...", model_path, device, dtype)
        tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=False)
        model = AutoModelForCausalLM.from_pretrained(
            model_path,
            torch_dtype=dtype,
            device_map="auto" if use_cuda else None,
            low_cpu_mem_usage=True,
        )
        if not use_cuda:
            model = model.to(device)
        model.eval()

        self._qwen_tokenizer = tokenizer
        self._qwen_model = model
        self._qwen_device = device

    def _call_local_qwen(
        self,
        prompt: str,
        system_prompt: str,
        temperature: float,
        max_new_tokens: int,
    ) -> str:
        # Respect compact VRAM budget for local Qwen.
        max_chars = max(1200, self.cfg.qwen_section_char_budget + 1200)
        compact_prompt = _truncate_for_qwen(prompt, max_chars)

        if self._local_caller is not None:
            return self._local_caller(compact_prompt, system_prompt, temperature, max_new_tokens)

        import torch

        with self._qwen_lock:
            self._load_qwen_locked()
            tokenizer = self._qwen_tokenizer
            model = self._qwen_model
            assert tokenizer is not None and model is not None

            messages: list[dict[str, str]] = []
            if system_prompt.strip():
                messages.append({"role": "system", "content": system_prompt.strip()})
            messages.append({"role": "user", "content": compact_prompt})

            if hasattr(tokenizer, "apply_chat_template"):
                rendered = tokenizer.apply_chat_template(
                    messages,
                    tokenize=False,
                    add_generation_prompt=True,
                )
            else:
                rendered = f"{system_prompt}\n\n{compact_prompt}" if system_prompt else compact_prompt

            inputs = tokenizer(rendered, return_tensors="pt", truncation=True, max_length=3072)
            inputs = {k: v.to(model.device) for k, v in inputs.items()}
            input_len = inputs["input_ids"].shape[1]

            try:
                do_sample = temperature > 0.05
                gen_kwargs: dict[str, Any] = {
                    "max_new_tokens": min(max_new_tokens, self.cfg.qwen_max_new_tokens),
                    "do_sample": do_sample,
                    "pad_token_id": tokenizer.eos_token_id,
                }
                if do_sample:
                    gen_kwargs["temperature"] = temperature
                    gen_kwargs["top_p"] = 0.9

                with torch.no_grad():
                    output_ids = model.generate(**inputs, **gen_kwargs)

                new_tokens = output_ids[0][input_len:]
                decoded = tokenizer.decode(new_tokens, skip_special_tokens=True).strip()
                if not decoded:
                    raise RuntimeError("Local Qwen returned an empty response.")
                return decoded
            except Exception:
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                raise

    def generate(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        force_local: bool = False,
        temperature: float = 0.25,
        max_output_tokens: int = 2048,
    ) -> LLMResult:
        """Generate text using Gemini primary and falling back automatically to local Qwen."""
        gemini_error: str | None = None

        if not force_local:
            if self.cfg.has_gemini_key or self._gemini_caller is not None:
                try:
                    text = self._call_gemini(prompt, system_prompt, temperature, max_output_tokens)
                    return LLMResult(text=text, model_used=self.gemini_label, fallback_used=False)
                except Exception as exc:
                    gemini_error = str(exc)
                    logger.warning("Gemini call failed (%s). Falling back to local Qwen.", gemini_error)
            else:
                gemini_error = "GOOGLE_API_KEY not configured"

        try:
            text = self._call_local_qwen(
                prompt,
                system_prompt,
                temperature,
                min(max_output_tokens, self.cfg.qwen_max_new_tokens),
            )
            return LLMResult(
                text=text,
                model_used=self.qwen_label,
                fallback_used=not force_local,
                error_reason=gemini_error,
            )
        except Exception as local_exc:
            details = []
            if gemini_error:
                details.append(f"Gemini: {gemini_error}")
            details.append(f"Local Qwen: {local_exc}")
            raise RuntimeError("All LLM backends failed — " + " | ".join(details)) from local_exc

    def generate_text(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        force_local: bool = False,
        temperature: float = 0.25,
        max_output_tokens: int = 2048,
    ) -> tuple[str, str]:
        """Convenience wrapper returning (text, model_used)."""
        result = self.generate(
            prompt,
            system_prompt=system_prompt,
            force_local=force_local,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )
        return result.text, result.model_used

    def active_budget(self, force_local: bool = False) -> int:
        """Return the safe transcript section char budget for the expected active model."""
        if force_local or (not self.cfg.has_gemini_key and self._gemini_caller is None):
            return self.cfg.qwen_section_char_budget
        return self.cfg.gemini_section_char_budget
