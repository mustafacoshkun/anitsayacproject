"""OpenAI uyumlu yerel LLM istemcisi (mlx_lm.server / vLLM).

`local_only: true` iken yalnızca localhost veya özel ağ (LAN) adreslerine bağlanır; bulut uç noktası reddedilir
(etik taahhüdü: hiçbir veri bulut LLM'e gönderilmez).
"""

from __future__ import annotations

import ipaddress
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from anitsayac.extract.prompts import build_user_message, load_system_prompt
from anitsayac.extract.schema import FIELDS, FieldSpec, response_json_schema

MAX_RETRIES = 2

# Biçim düzeltme isteği (09.12.2026): model alanları {value, evidence, confidence} nesnesi yerine düz değer
# olarak döndürdüğünde önceki yanıt sohbete eklenir ve bu mesajla bir kez yeniden istenir.
CORRECTION_MESSAGE = (
    "Yanıtındaki bazı alanlar istenen biçimde değil. Her alanı "
    '{"value": ..., "evidence": ..., "confidence": ...} nesnesi olarak yeniden ver. '
    "Kanıtı haber metninden birebir alıntıla; destekleyen ifade yoksa value=\"bilinmiyor\" ve evidence=null ver. "
    "Yalnızca JSON döndür."
)


class NonLocalEndpointError(RuntimeError):
    pass


class ExtractionFailedError(RuntimeError):
    pass


def is_local_endpoint(base_url: str) -> bool:
    host = urlsplit(base_url).hostname or ""
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False  # alan adları (ör. bir bulut API'si) kabul edilmez
    return ip.is_loopback or ip.is_private


@dataclass
class ExtractionResponse:
    output: dict[str, Any]  # ham model çıktısı (doğrulama öncesi)
    model: str
    prompt_version: str
    temperature: float
    attempts: int
    latency_s: float
    usage: dict[str, Any]


class LocalLLMClient:
    def __init__(self, base_url: str, model: str, local_only: bool = True, timeout: float = 300) -> None:
        if local_only and not is_local_endpoint(base_url):
            raise NonLocalEndpointError(
                f"{base_url} yerel bir adres değil; local_only=true iken kullanılamaz."
            )
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.load(resp)

    def extract(
        self,
        source_text: str,
        prompt_version: str,
        fields: tuple[FieldSpec, ...] = FIELDS,
        temperature: float = 0,
        max_tokens: int = 2000,
    ) -> ExtractionResponse:
        messages = [
            {"role": "system", "content": load_system_prompt(prompt_version)},
            {"role": "user", "content": build_user_message(source_text, fields)},
        ]
        return self._run(messages, prompt_version, fields, temperature, max_tokens)

    def correct(
        self,
        source_text: str,
        prompt_version: str,
        previous_output: dict[str, Any],
        fields: tuple[FieldSpec, ...] = FIELDS,
        temperature: float = 0,
        max_tokens: int = 2000,
        message: str = CORRECTION_MESSAGE,
    ) -> ExtractionResponse:
        """Biçimi bozuk önceki yanıtı sohbete ekleyip düzeltme mesajıyla yeniden ister."""
        messages = [
            {"role": "system", "content": load_system_prompt(prompt_version)},
            {"role": "user", "content": build_user_message(source_text, fields)},
            {"role": "assistant", "content": json.dumps(previous_output, ensure_ascii=False)},
            {"role": "user", "content": message},
        ]
        return self._run(messages, prompt_version, fields, temperature, max_tokens)

    def _run(
        self,
        messages: list[dict[str, str]],
        prompt_version: str,
        fields: tuple[FieldSpec, ...],
        temperature: float,
        max_tokens: int,
    ) -> ExtractionResponse:
        payload = {
            "model": self.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": messages,
            # Gemma 4 / Qwen3.5 dusunme modunu kapatir (yoksa yanit token siniri icinde gelmez)
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "extraction", "strict": True, "schema": response_json_schema(fields)},
            },
        }
        last_error: Exception | None = None
        t0 = time.monotonic()
        for attempt in range(1, MAX_RETRIES + 2):  # ilk deneme + en fazla 2 yeniden deneme
            try:
                resp = self._post("/chat/completions", payload)
                content = resp["choices"][0]["message"].get("content") or ""
                # mlx_lm.server json_schema'yi zorlamaz; olasi ```json cercevesi temizlenir
                content = content.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
                # Model bazen geçerli JSON nesnesinden sonra fazladan metin yazar ("Extra data");
                # ilk JSON nesnesi alınır, geri kalanı atılır (04.12.2026).
                output, _ = json.JSONDecoder().raw_decode(content[max(content.find("{"), 0):])
                if not isinstance(output, dict):
                    raise ValueError("Çıktı JSON nesnesi değil.")
                return ExtractionResponse(
                    output=output,
                    model=self.model,
                    prompt_version=prompt_version,
                    temperature=temperature,
                    attempts=attempt,
                    latency_s=time.monotonic() - t0,
                    usage=resp.get("usage", {}),
                )
            except (urllib.error.URLError, json.JSONDecodeError, KeyError, ValueError) as exc:
                last_error = exc
        raise ExtractionFailedError(f"{MAX_RETRIES + 1} denemede geçerli çıktı alınamadı: {last_error}")
