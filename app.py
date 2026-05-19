import os
import tempfile

import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv
from anthropic import Anthropic

from src.extractor import DEFAULT_MODEL, extract_candidate
from src.models import ProcessingError, ScoredCandidate
from src.pdf_parser import parse_pdf
from src.scorer import score_candidate
from src.critique import critique_and_maybe_revise

load_dotenv()

Result = ScoredCandidate | ProcessingError

MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def score_color(score: int) -> str:
    if score >= 80:
        return "green"
    elif score >= 60:
        return "orange"
    return "red"


def score_emoji(score: int) -> str:
    if score >= 80:
        return "🟢"
    elif score >= 60:
        return "🟡"
    return "🔴"


def radar_chart(candidate: ScoredCandidate) -> go.Figure:
    categories = ["Skills", "Experience", "Role Relevance"]
    values = [
        candidate.skills_match.score,
        candidate.experience_match.score,
        candidate.role_relevance.score,
    ]
    fig = go.Figure(go.Scatterpolar(
        r=values + [values[0]],
        theta=categories + [categories[0]],
        fill="toself",
        fillcolor="rgba(99, 110, 250, 0.25)",
        line=dict(color="rgb(99, 110, 250)", width=2),
    ))
    fig.update_layout(
        polar=dict(
            radialaxis=dict(visible=True, range=[0, 100], tickfont=dict(size=9)),
        ),
        showlegend=False,
        margin=dict(l=30, r=30, t=30, b=30),
        height=260,
    )
    return fig


def leaderboard_chart(candidates: list[ScoredCandidate]) -> go.Figure:
    names = [c.profile.name for c in reversed(candidates)]
    dims = [
        ("Skills",        [c.skills_match.score for c in reversed(candidates)],      "#636EFA"),
        ("Experience",    [c.experience_match.score for c in reversed(candidates)],  "#EF553B"),
        ("Role Relevance",[c.role_relevance.score for c in reversed(candidates)],    "#00CC96"),
        ("Overall Fit",   [c.overall_fit.score for c in reversed(candidates)],       "#AB63FA"),
    ]
    fig = go.Figure()
    for label, scores, color in dims:
        fig.add_trace(go.Bar(
            name=label,
            y=names,
            x=scores,
            orientation="h",
            marker_color=color,
        ))
    fig.update_layout(
        barmode="group",
        xaxis=dict(range=[0, 100], title="Score"),
        yaxis=dict(title=""),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        height=max(220, len(candidates) * 90),
        margin=dict(l=10, r=10, t=50, b=40),
    )
    return fig


def process_one(client, pdf_path, filename, jd_text, model, self_critique):
    """Run one resume through parse -> extract -> score (-> critique)."""
    try:
        resume_text = parse_pdf(pdf_path)
    except Exception as e:
        return ProcessingError(source_file=filename, stage="parse", message=str(e))

    try:
        profile = extract_candidate(client, resume_text, model=model)
    except Exception as e:
        return ProcessingError(source_file=filename, stage="extract", message=str(e))

    try:
        scored = score_candidate(client, profile, jd_text, filename, model=model)
    except Exception as e:
        return ProcessingError(source_file=filename, stage="score", message=str(e))

    if self_critique:
        try:
            scored = critique_and_maybe_revise(client, scored, jd_text, model=model)
        except Exception:
            pass

    return scored


# ── Page config ──────────────────────────────────────────────────────────────
st.set_page_config(page_title="Resume Matcher", layout="wide")
st.title("Resume Matcher")
st.caption("Upload a job description and resumes to rank and compare candidates visually.")

# ── Sidebar ──────────────────────────────────────────────────────────────────
with st.sidebar:
    st.header("Settings")
    model = st.text_input("Claude model", value=DEFAULT_MODEL)
    self_critique = st.checkbox("Enable self-critique (extra LLM call per resume)")

# ── File uploads ─────────────────────────────────────────────────────────────
col1, col2 = st.columns(2)
with col1:
    st.subheader("Job Description")
    jd_file = st.file_uploader("Upload JD (TXT)", type=["txt"])
with col2:
    st.subheader("Resumes")
    resume_files = st.file_uploader(
        "Upload resumes (PDF)", type=["pdf"], accept_multiple_files=True
    )

# ── Run ───────────────────────────────────────────────────────────────────────
if st.button("Match Resumes", type="primary"):
    if not os.getenv("ANTHROPIC_API_KEY"):
        st.error("ANTHROPIC_API_KEY is not set. Add it to your .env file.")
        st.stop()
    if not jd_file:
        st.error("Please upload a job description file.")
        st.stop()
    if not resume_files:
        st.error("Please upload at least one resume PDF.")
        st.stop()

    jd_text = jd_file.read().decode("utf-8")

    with st.expander("Parsed Job Description"):
        st.text(jd_text)

    client = Anthropic()
    results: list[Result] = []
    progress = st.progress(0, text="Processing resumes…")

    for i, resume_file in enumerate(resume_files):
        progress.progress(
            i / len(resume_files),
            text=f"Processing {resume_file.name} ({i + 1}/{len(resume_files)})…",
        )
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(resume_file.read())
            tmp_path = tmp.name

        result = process_one(client, tmp_path, resume_file.name, jd_text, model, self_critique)
        os.unlink(tmp_path)
        results.append(result)

    progress.progress(1.0, text="Done!")

    scored = sorted(
        [r for r in results if isinstance(r, ScoredCandidate)],
        key=lambda c: c.overall_fit.score,
        reverse=True,
    )
    errors = [r for r in results if isinstance(r, ProcessingError)]

    # ── Summary metrics ───────────────────────────────────────────────────────
    if scored:
        avg = round(sum(c.overall_fit.score for c in scored) / len(scored))
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Candidates Scored", len(scored))
        m2.metric("Top Candidate", scored[0].profile.name)
        m3.metric("Top Score", f"{scored[0].overall_fit.score} / 100")
        m4.metric("Average Score", f"{avg} / 100")

        st.divider()

        # ── Leaderboard chart ─────────────────────────────────────────────────
        st.subheader("Score Comparison")
        st.plotly_chart(leaderboard_chart(scored), use_container_width=True)

        st.divider()

        # ── Per-candidate cards ───────────────────────────────────────────────
        st.subheader("Candidate Details")

        for rank, c in enumerate(scored, 1):
            medal = MEDALS.get(rank, f"#{rank}")
            overall = c.overall_fit.score

            with st.expander(
                f"{medal} {c.profile.name} — {score_emoji(overall)} {overall} / 100",
                expanded=(rank == 1),
            ):
                left, right = st.columns([3, 2])

                with left:
                    # Meta row
                    st.markdown(
                        f"**{c.profile.years_experience} yrs experience** &nbsp;·&nbsp; "
                        f"`{c.source_file}`"
                    )

                    # Skills as inline code tags
                    st.markdown("**Skills**")
                    st.markdown(" &nbsp; ".join(f"`{s}`" for s in c.profile.skills))

                    st.markdown("---")
                    st.markdown("**Score Breakdown**")

                    dims = [
                        ("Skills Match",     c.skills_match),
                        ("Experience Match", c.experience_match),
                        ("Role Relevance",   c.role_relevance),
                        ("Overall Fit",      c.overall_fit),
                    ]
                    for label, dim in dims:
                        bar_col, val_col = st.columns([5, 1])
                        bar_col.progress(dim.score / 100, text=label)
                        val_col.markdown(
                            f"<div style='padding-top:6px;font-weight:bold;"
                            f"color:{score_color(dim.score)}'>{dim.score}</div>",
                            unsafe_allow_html=True,
                        )

                    st.markdown("---")
                    st.markdown(f"_{c.reasoning}_")

                    if c.gaps:
                        st.markdown("**Gaps**")
                        for gap in c.gaps:
                            icon = (
                                "🔴" if gap.category == "skill"
                                else "🟡" if gap.category == "experience"
                                else "⚪"
                            )
                            st.markdown(f"{icon} **{gap.category}** — {gap.detail}")

                with right:
                    st.plotly_chart(
                        radar_chart(c),
                        use_container_width=True,
                        key=f"radar_{rank}",
                    )

                    # Dimension reasoning in a compact info block
                    for label, dim in dims[:-1]:
                        st.markdown(f"**{label}** ({dim.score})")
                        st.caption(dim.reasoning)

    # ── Errors ────────────────────────────────────────────────────────────────
    if errors:
        st.divider()
        st.subheader("Processing Errors")
        for e in errors:
            st.error(f"**{e.source_file}** failed at `{e.stage}`: {e.message}")
