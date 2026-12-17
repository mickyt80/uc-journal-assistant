"""Stand-in pipelines for day 1. Replaced by the LangGraph graph on day 2, which must return the same
PipelineResult. Neither stub calls a model, the MCP server or the database."""

from __future__ import annotations

from eval.models import PipelineResult


class EmptyPipeline:
    """Finds nothing, drafts nothing: the floor every real pipeline must beat."""

    name = "stub-empty"

    def run(self, claimant_id: int, message: str) -> PipelineResult:
        return PipelineResult(status="needs_human")


class FixedPipeline:
    """Gives the same answer to every message: one payment query, not vulnerable, a holding reply.
    Shows what a pipeline that ignores the message would score."""

    name = "stub-fixed"
    DRAFT = ("Thank you for your message. A case manager will look at your payment and reply in your "
             "journal soon.")

    def run(self, claimant_id: int, message: str) -> PipelineResult:
        return PipelineResult(issues=[("payment_query", False)], draft=self.DRAFT, status="awaiting_approval")
