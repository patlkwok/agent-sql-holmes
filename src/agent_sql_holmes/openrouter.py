from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import httpx2

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"


@dataclass(frozen=True)
class OpenRouterModel:
    id: str
    name: str
    context_length: int | None
    prompt_price: str | None
    completion_price: str | None
    tool_capable: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class OpenRouterToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class OpenRouterChatCompletion:
    assistant_message: dict[str, Any]
    tool_call: OpenRouterToolCall | None
    finish_reason: str | None
    usage: dict[str, int | str]


def parse_openrouter_models(payload: object) -> tuple[OpenRouterModel, ...]:
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("OpenRouter returned an invalid model list")

    parsed: list[OpenRouterModel] = []
    for item in payload["data"]:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str) or "/" not in model_id:
            continue
        name = item.get("name")
        pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}
        supported = item.get("supported_parameters")
        supported_parameters = supported if isinstance(supported, list) else []
        context_length = item.get("context_length")
        parsed.append(
            OpenRouterModel(
                id=model_id,
                name=name if isinstance(name, str) and name else model_id,
                context_length=context_length if isinstance(context_length, int) else None,
                prompt_price=(
                    pricing.get("prompt") if isinstance(pricing.get("prompt"), str) else None
                ),
                completion_price=(
                    pricing.get("completion")
                    if isinstance(pricing.get("completion"), str)
                    else None
                ),
                tool_capable="tools" in supported_parameters,
            )
        )
    return tuple(sorted(parsed, key=lambda model: (model.name.casefold(), model.id)))


async def fetch_openrouter_models(api_key: str) -> tuple[OpenRouterModel, ...]:
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    async with httpx2.AsyncClient(timeout=15.0) as client:
        response = await client.get(
            OPENROUTER_MODELS_URL,
            headers=headers,
            params={"output_modalities": "text"},
        )
        response.raise_for_status()
        return parse_openrouter_models(response.json())


def parse_chat_completion(payload: object) -> OpenRouterChatCompletion:
    if not isinstance(payload, dict):
        raise ValueError("OpenRouter returned an invalid chat response")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ValueError("OpenRouter returned no chat choice")
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        raise ValueError("OpenRouter returned an invalid assistant message")

    tool_call = None
    tool_calls = message.get("tool_calls")
    if isinstance(tool_calls, list) and tool_calls and isinstance(tool_calls[0], dict):
        first_call = tool_calls[0]
        function = first_call.get("function")
        if isinstance(function, dict):
            call_id = first_call.get("id")
            name = function.get("name")
            arguments = function.get("arguments")
            if all(isinstance(value, str) for value in (call_id, name, arguments)):
                tool_call = OpenRouterToolCall(
                    id=call_id,
                    name=name,
                    arguments=arguments,
                )

    raw_usage = payload.get("usage")
    usage_value = raw_usage if isinstance(raw_usage, dict) else {}
    completion_details = usage_value.get("completion_tokens_details")
    completion_detail_value = completion_details if isinstance(completion_details, dict) else {}
    prompt_details = usage_value.get("prompt_tokens_details")
    prompt_detail_value = prompt_details if isinstance(prompt_details, dict) else {}

    def integer(name: str, source: dict[str, Any] = usage_value) -> int:
        value = source.get(name, 0)
        return int(value) if isinstance(value, (int, float)) else 0

    raw_cost = usage_value.get("cost", 0)
    cost = str(raw_cost) if isinstance(raw_cost, (int, float, str)) else "0"
    assistant_message = {
        key: value
        for key, value in message.items()
        if key in {"role", "content", "tool_calls", "reasoning_details"}
    }
    return OpenRouterChatCompletion(
        assistant_message=assistant_message,
        tool_call=tool_call,
        finish_reason=(
            str(choice["finish_reason"]) if choice.get("finish_reason") is not None else None
        ),
        usage={
            "prompt_tokens": integer("prompt_tokens"),
            "completion_tokens": integer("completion_tokens"),
            "reasoning_tokens": integer("reasoning_tokens", completion_detail_value),
            "cached_tokens": integer("cached_tokens", prompt_detail_value),
            "total_tokens": integer("total_tokens"),
            "cost_usd": cost,
        },
    )


async def send_openrouter_chat(
    api_key: str,
    *,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> OpenRouterChatCompletion:
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "http://127.0.0.1",
        "X-OpenRouter-Title": "Agent SQL Holmes",
    }
    async with httpx2.AsyncClient(timeout=60.0) as client:
        response = await client.post(
            OPENROUTER_CHAT_URL,
            headers=headers,
            json={
                "model": model,
                "messages": messages,
                "tools": tools,
                "tool_choice": "auto",
                "parallel_tool_calls": False,
                "temperature": 0,
                "max_tokens": 2_048,
            },
        )
        response.raise_for_status()
        return parse_chat_completion(response.json())
