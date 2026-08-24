"""Tests for name normalisation and the cross-environment matcher."""

from __future__ import annotations

from fabricguard.domain.enums import ArtifactType, EvidenceKind, MatchStatus
from fabricguard.matching.matcher import Matcher, MatchOptions, match_snapshot
from fabricguard.matching.normalizer import (
    normalize_identifier,
    normalize_name,
    similarity,
    tokenize,
)

from .factories import artifact, mapping, snapshot

# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------


class TestNormalizeName:
    def test_lowercases_and_trims(self) -> None:
        assert normalize_name("  Regional Sales Report  ") == "regional sales report"

    def test_strips_accents(self) -> None:
        assert normalize_name("Répartition Régionale") == "repartition regionale"

    def test_collapses_punctuation_and_whitespace(self) -> None:
        assert normalize_name("Ventes  Régionales_2026 (v2)") == "ventes regionales 2026 v2"

    def test_two_spellings_of_the_same_name_converge(self) -> None:
        assert normalize_name("Customer Churn Report") == normalize_name("customer   churn-report")

    def test_empty_and_whitespace_only(self) -> None:
        assert normalize_name("") == ""
        assert normalize_name("   ") == ""

    def test_distinct_names_stay_distinct(self) -> None:
        assert normalize_name("Regional Sales Report") != normalize_name("Regional Sales Forecast")


class TestNormalizeIdentifier:
    def test_casefolds_and_trims(self) -> None:
        assert normalize_identifier("  LG-Report-001  ") == "lg-report-001"

    def test_none_stays_none(self) -> None:
        assert normalize_identifier(None) is None

    def test_blank_becomes_none(self) -> None:
        assert normalize_identifier("   ") is None

    def test_internal_punctuation_preserved(self) -> None:
        assert normalize_identifier("lg_report.001") == "lg_report.001"


class TestTokenize:
    def test_splits_normalized_words(self) -> None:
        assert tokenize("Regional Sales Report") == ("regional", "sales", "report")

    def test_empty_name(self) -> None:
        assert tokenize("") == ()


class TestSimilarity:
    def test_identical_after_normalisation_is_one(self) -> None:
        assert similarity("Regional Sales Report", "regional   sales report") == 1.0

    def test_unrelated_names_score_low(self) -> None:
        assert similarity("Regional Sales Report", "Warehouse Capacity Model") < 0.5

    def test_close_rename_scores_high_but_not_one(self) -> None:
        ratio = similarity("Regional Sales Report", "Regional Sales Report v2")
        assert 0.8 < ratio < 1.0

    def test_blank_name_scores_zero(self) -> None:
        assert similarity("", "Regional Sales Report") == 0.0

    def test_is_symmetric(self) -> None:
        assert similarity("Alpha Report", "Alpha Reports") == similarity(
            "Alpha Reports", "Alpha Report"
        )


# ---------------------------------------------------------------------------
# Matcher: exact evidence
# ---------------------------------------------------------------------------


class TestExactMatching:
    def test_same_logical_id_merges_across_environments(self) -> None:
        artifacts = [
            artifact("dev-1", "Sales Report", environment_id="DEV", logical_id="lg-sales"),
            artifact("test-1", "Sales Report", environment_id="TEST", logical_id="lg-sales"),
            artifact("prod-1", "Sales Report", environment_id="PROD", logical_id="lg-sales"),
        ]
        groups = Matcher().match(snapshot(artifacts))

        assert len(groups) == 1
        group = groups[0]
        # Member order follows the configured promotion order (DEV, TEST, PROD),
        # not alphabetical order.
        assert group.member_ids == ("dev-1", "test-1", "prod-1")
        assert group.confidence == 100
        assert group.status is MatchStatus.COMPLETE
        assert not group.requires_human_confirmation
        assert any(e.kind is EvidenceKind.LOGICAL_ID for e in group.evidence)

    def test_same_normalized_name_merges_when_no_logical_id(self) -> None:
        artifacts = [
            artifact(
                "dev-1",
                "Warehouse Capacity Model",
                environment_id="DEV",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
            ),
            artifact(
                "prod-1",
                "warehouse   capacity model",
                environment_id="PROD",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
            ),
        ]
        groups = Matcher().match(snapshot(artifacts))

        assert len(groups) == 1
        group = groups[0]
        assert group.confidence == 85
        assert any(e.kind is EvidenceKind.NORMALIZED_NAME for e in group.evidence)
        # Below the auto-confirmation threshold: a name-only match still needs a human look.
        assert group.requires_human_confirmation

    def test_different_types_never_merge(self) -> None:
        artifacts = [
            artifact(
                "dev-1",
                "Sales",
                environment_id="DEV",
                logical_id="lg-x",
                artifact_type=ArtifactType.REPORT,
            ),
            artifact(
                "dev-2",
                "Sales",
                environment_id="DEV",
                logical_id="lg-x",
                artifact_type=ArtifactType.SEMANTIC_MODEL,
            ),
        ]
        groups = Matcher().match(snapshot(artifacts))

        # Two singleton groups: identical logical id does not bridge a type mismatch.
        assert len(groups) == 2
        assert {g.artifact_type for g in groups} == {
            ArtifactType.REPORT,
            ArtifactType.SEMANTIC_MODEL,
        }

    def test_source_mapping_links_differently_named_artifacts(self) -> None:
        artifacts = [
            artifact("dev-1", "Sales Report (legacy name)", environment_id="DEV"),
            artifact("prod-1", "Sales Performance Report", environment_id="PROD"),
        ]
        mappings = [mapping("map-sales", ["dev-1", "prod-1"], artifact_type=ArtifactType.REPORT)]
        groups = Matcher().match(snapshot(artifacts, source_mappings=mappings))

        assert len(groups) == 1
        group = groups[0]
        assert group.confidence == 95
        assert any(e.kind is EvidenceKind.SOURCE_MAPPING for e in group.evidence)


# ---------------------------------------------------------------------------
# Matcher: ambiguity and conflict
# ---------------------------------------------------------------------------


class TestAmbiguousAndConflicting:
    def test_similarity_proposes_a_candidate_but_never_merges(self) -> None:
        artifacts = [
            artifact("dev-1", "Regional Sales Report", environment_id="DEV"),
            artifact("prod-1", "Regional Sales Report v2", environment_id="PROD"),
        ]
        groups = Matcher(MatchOptions(similarity_threshold=0.80)).match(snapshot(artifacts))

        # Never merged: two groups remain, not one.
        assert len(groups) == 2
        for group in groups:
            assert group.member_ids in (("dev-1",), ("prod-1",))
            assert group.requires_human_confirmation
            assert len(group.rejected_candidates) == 1
            assert group.rejected_candidates[0].similarity is not None
            assert group.rejected_candidates[0].similarity >= 0.80

    def test_below_threshold_similarity_proposes_nothing(self) -> None:
        artifacts = [
            artifact("dev-1", "Regional Sales Report", environment_id="DEV"),
            artifact("prod-1", "Completely Unrelated Thing", environment_id="PROD"),
        ]
        groups = Matcher(MatchOptions(similarity_threshold=0.88)).match(snapshot(artifacts))

        assert len(groups) == 2
        assert all(not g.rejected_candidates for g in groups)

    def test_duplicate_name_in_one_environment_is_ambiguous(self) -> None:
        artifacts = [
            artifact("dev-a", "Customer Churn Report", environment_id="DEV"),
            artifact("dev-b", "Customer Churn Report", environment_id="DEV"),
            artifact("prod-1", "Customer Churn Report", environment_id="PROD"),
        ]
        groups = Matcher().match(snapshot(artifacts))

        assert len(groups) == 1
        group = groups[0]
        assert group.is_ambiguous
        assert group.status is MatchStatus.AMBIGUOUS
        assert set(group.members_by_environment["DEV"]) == {"dev-a", "dev-b"}

    def test_incompatible_logical_ids_refuse_the_merge(self) -> None:
        artifacts = [
            artifact(
                "dev-1", "Supply Chain Risk Report", environment_id="DEV", logical_id="lg-original"
            ),
            artifact(
                "test-1",
                "Supply Chain Risk Report",
                environment_id="TEST",
                logical_id="lg-recreated",
            ),
        ]
        groups = Matcher().match(snapshot(artifacts))

        assert len(groups) == 2
        for group in groups:
            assert group.identity_conflict_group_ids
            assert group.requires_human_confirmation
            assert group.status is MatchStatus.AMBIGUOUS
            assert any(e.kind is EvidenceKind.IDENTITY_CONFLICT for e in group.evidence)
        ids = {g.group_id for g in groups}
        for group in groups:
            assert set(group.identity_conflict_group_ids) == ids - {group.group_id}

    def test_matching_logical_ids_are_not_a_conflict_even_with_shared_name(self) -> None:
        artifacts = [
            artifact("dev-1", "Sales Report", environment_id="DEV", logical_id="lg-sales"),
            artifact("test-1", "Sales Report", environment_id="TEST", logical_id="lg-sales"),
        ]
        groups = Matcher().match(snapshot(artifacts))

        assert len(groups) == 1
        assert not groups[0].identity_conflict_group_ids


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------


class TestDeterminism:
    def test_two_matches_of_the_same_snapshot_are_identical(self) -> None:
        artifacts = [
            artifact("dev-1", "Sales Report", environment_id="DEV", logical_id="lg-sales"),
            artifact("test-1", "Sales Report", environment_id="TEST", logical_id="lg-sales"),
            artifact("dev-orphan", "Sandbox Thing", environment_id="DEV"),
        ]
        snap = snapshot(artifacts)

        first = match_snapshot(snap)
        second = match_snapshot(snap)

        assert first == second

    def test_group_ids_do_not_depend_on_input_order(self) -> None:
        a = artifact("dev-1", "Sales Report", environment_id="DEV", logical_id="lg-sales")
        b = artifact("test-1", "Sales Report", environment_id="TEST", logical_id="lg-sales")

        forward = match_snapshot(snapshot([a, b]))
        backward = match_snapshot(snapshot([b, a]))

        assert forward == backward
