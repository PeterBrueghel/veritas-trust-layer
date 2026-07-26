"""Formatter-Stufe der Pipeline (SPEC_SPRINT2 §4 Schritt 5)."""

from __future__ import annotations

from ..models import (
    CriticResult,
    FinalAnswer,
    GroundingReport,
    Verdict,
)


def _apply_downgrade(text: str, statement_text: str) -> str:
    """Ersetzt den Marker nach ``statement_text`` durch [nicht belegt]."""
    idx = text.find(statement_text)
    if idx == -1:
        return text
    marker_idx = text.find("[belegt]", idx + len(statement_text))
    if marker_idx == -1:
        return text
    return (
        text[:marker_idx] + "[nicht belegt]" + text[marker_idx + len("[belegt]"):]
    )


def _confidence_note(report: GroundingReport, critic_applied: bool) -> str:
    """Qualitative Einschätzung — niemals numerisch (§6.3 der Direktive)."""
    ratio = report.verified_ratio
    if report.has_conflict:
        level = "eingeschränkt — ein Konflikt zwischen Quellen ist offen"
    elif ratio >= 0.999:
        level = "hoch — alle prüfbaren Aussagen sind belegt"
    elif ratio >= 0.5:
        level = "mittel — ein Teil der prüfbaren Aussagen ist nicht gedeckt"
    else:
        level = "niedrig — die meisten prüfbaren Aussagen sind nicht gedeckt"
    if not critic_applied:
        level += "; der semantische Kritiker-Check konnte nicht angewendet werden"
    return f"Vertrauensniveau: {level}."


def format_answer(
    draft: str,
    report: GroundingReport,
    critic_result: CriticResult,
) -> FinalAnswer:
    """Wendet CriticIssues an und stellt die FinalAnswer zusammen.

    Bei ``parse_ok=False``: Ausgabe = Draft + GroundingReport
    (Graceful Degradation).
    """
    critic_applied = critic_result.parse_ok
    if critic_applied:
        text = critic_result.revised_answer
    else:
        text = draft

    conflict_notes: list[str] = []
    for issue in critic_result.issues if critic_applied else []:
        if issue.action == "downgrade_marker":
            text = _apply_downgrade(text, issue.statement_text)
        elif issue.action == "add_conflict_note":
            conflict_notes.append(
                f"Konflikt-Hinweis zu »{issue.statement_text}«: "
                f"{issue.rationale}"
            )

    if conflict_notes:
        text += "\n\n" + "\n".join(conflict_notes)

    # "Offen:"-Sektion (Pflicht bei verified_ratio < 1.0 oder Konflikt)
    open_points: list[str] = []
    for verdict in report.verdicts:
        if verdict.verdict is Verdict.UNSUPPORTED:
            open_points.append(
                f"Nicht belegt: »{verdict.statement.text}« ({verdict.detail})"
            )
        elif verdict.verdict is Verdict.CONFLICT:
            open_points.append(
                f"Konflikt: »{verdict.statement.text}« — {verdict.detail}"
            )
    for issue in critic_result.issues if critic_applied else []:
        if issue.action != "keep" and issue.issue in (
            "conflict_unresolved",
            "unsupported_claim",
        ):
            open_points.append(
                f"Kritiker: {issue.issue} bei »{issue.statement_text}« — "
                f"{issue.rationale}"
            )

    if open_points and (report.verified_ratio < 1.0 or report.has_conflict):
        text += "\n\nOffen:\n" + "\n".join(f"- {p}" for p in open_points)

    return FinalAnswer(
        text=text,
        grounding=report,
        critic_applied=critic_applied,
        open_points=open_points,
        confidence_note=_confidence_note(report, critic_applied),
    )
