from agent_sql_holmes.openrouter import parse_chat_completion, parse_openrouter_models


def test_model_list_is_sanitized_and_marks_tool_support() -> None:
    models = parse_openrouter_models(
        {
            "data": [
                {
                    "id": "example/model-b",
                    "name": "Model B",
                    "context_length": 128_000,
                    "pricing": {"prompt": "0.000001", "completion": "0.000002"},
                    "supported_parameters": ["temperature", "tools"],
                    "secret_provider_metadata": "must not escape",
                },
                {
                    "id": "example/model-a",
                    "name": "Model A",
                    "supported_parameters": ["temperature"],
                },
            ],
            "authorization": "must not escape",
        }
    )

    assert tuple(model.id for model in models) == (
        "example/model-a",
        "example/model-b",
    )
    assert models[0].tool_capable is False
    assert models[1].tool_capable is True
    assert "secret_provider_metadata" not in models[1].to_dict()
    assert "authorization" not in models[1].to_dict()


def test_chat_completion_parser_extracts_one_tool_and_usage() -> None:
    completion = parse_chat_completion(
        {
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "type": "function",
                                "function": {
                                    "name": "query_sql",
                                    "arguments": '{"sql":"SELECT 1"}',
                                },
                            }
                        ],
                    },
                }
            ],
            "usage": {
                "prompt_tokens": 20,
                "completion_tokens": 5,
                "total_tokens": 25,
                "cost": 0.0012,
                "completion_tokens_details": {"reasoning_tokens": 2},
                "prompt_tokens_details": {"cached_tokens": 3},
            },
        }
    )

    assert completion.tool_call is not None
    assert completion.tool_call.name == "query_sql"
    assert completion.usage == {
        "prompt_tokens": 20,
        "completion_tokens": 5,
        "reasoning_tokens": 2,
        "cached_tokens": 3,
        "total_tokens": 25,
        "cost_usd": "0.0012",
    }
