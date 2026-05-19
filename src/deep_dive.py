from anthropic import Anthropic
from src.models import ScoredCandidate, DeepDiveReport
from src.prompts import DEEP_DIVE_SYSTEM_PROMPT

DEFAULT_MODEL = "claude-sonnet-4-6"
DEEP_DIVE_TOOL_NAME = "record_deep_dive"

def deep_dive_candidate(
    client: Anthropic,
    candidate: ScoredCandidate,
    jd: str,
    model: str = DEFAULT_MODEL,
) -> DeepDiveReport:
    tool = {
        "name": DEEP_DIVE_TOOL_NAME,
        "description": "Write a deep-dive report on a shortlisted candidate for the hiring manager.",
        "input_schema": DeepDiveReport.model_json_schema(),
    }

    content = [
        {
            "type": "text",
            "text": f"JOB DESCRIPTION:\n{jd}",
            "cache_control": {"type": "ephemeral"},
        },
        {
            "type": "text",
            "text": f"CANDIDATE SCORES AND PROFILE:\n{candidate.model_dump_json(indent=2)}",
        },
    ]

    response = client.messages.create(
        model=model,
        tools=[tool],
        max_tokens=2048,
        system=DEEP_DIVE_SYSTEM_PROMPT,
        tool_choice={"type": "tool", "name": DEEP_DIVE_TOOL_NAME},
        messages=[{"role": "user", "content": content}],
    )

    tool_use = next(block for block in response.content if block.type == "tool_use")
    return DeepDiveReport.model_validate(tool_use.input)

