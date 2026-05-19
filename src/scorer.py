from statistics import median

from anthropic import Anthropic

from src.models import CandidateProfile, DimensionScore, ScoreReport, ScoredCandidate
from src.prompts import SCORING_SYSTEM_PROMPT

DEFAULT_MODEL = "claude-sonnet-4-6"
SCORING_TOOL_NAME = "record_score"


def score_candidate(
    client: Anthropic,
    profile: CandidateProfile,
    jd: str,
    source_file: str,
    model: str = DEFAULT_MODEL,
) -> ScoredCandidate:
    tool = {
        "name": SCORING_TOOL_NAME,
        "description": "Record the score for a candidate based on their resume and the job description.",
        "input_schema": ScoreReport.model_json_schema(),
    }

    profile_text = profile.model_dump_json(indent=2)
    content = [
        # JD is the same for every resume in a batch — cache it so calls 2+ are cheaper.
        {
            "type": "text",
            "text": f"JOB DESCRIPTION:\n{jd}",
            "cache_control": {"type": "ephemeral"},
        },
        {
            "type": "text",
            "text": f"CANDIDATE PROFILE:\n{profile_text}",
        },
    ]

    response = client.messages.create(
        model=model,
        tools=[tool],
        max_tokens=2048,
        system=SCORING_SYSTEM_PROMPT,
        tool_choice={"type": "tool", "name": SCORING_TOOL_NAME},
        messages=[{"role": "user", "content": content}],
    )

    tool_use = next(block for block in response.content if block.type == "tool_use")
    report = ScoreReport.model_validate(tool_use.input)

    return ScoredCandidate(
        profile=profile,
        source_file=source_file,
        **report.model_dump(),
    )


def score_candidate_ensemble(
    client: Anthropic,
    profile: CandidateProfile,
    jd: str,
    source_file: str,
    n: int = 3,
    model: str = DEFAULT_MODEL,
) -> ScoredCandidate:
    """Run N scoring calls and return median scores per dimension. Reasoning from the first run."""
    results = [score_candidate(client, profile, jd, source_file, model) for _ in range(n)]
    first = results[0]

    def median_dim(attr: str) -> DimensionScore:
        scores = [getattr(r, attr).score for r in results]
        return DimensionScore(
            score=round(median(scores)),
            reasoning=getattr(first, attr).reasoning,
        )

    return ScoredCandidate(
        profile=profile,
        source_file=source_file,
        skills_match=median_dim("skills_match"),
        experience_match=median_dim("experience_match"),
        role_relevance=median_dim("role_relevance"),
        overall_fit=median_dim("overall_fit"),
        reasoning=first.reasoning,
        gaps=first.gaps,
    )
