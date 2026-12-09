"""Synthetic tests for the general recomputation engine (no paper names)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from recompute import (
    classification_metrics,
    classify_table_shape,
    compare_object_to_text,
    contingency,
    count_unique,
    exactly_vs_at_least,
    extract_numbers_with_context,
    implied_count,
    label_order_consistency,
    median_stratum_vs_global,
    reconcile_denominators,
    summary_stats,
)


# REC-02


def test_contingency_prefers_fisher_with_small_expected_counts():
    result = contingency([[5, 1], [1, 7]])
    assert result["expected_below_5"] is True
    assert result["p_fisher"] is not None
    assert result["status"] == "consistent"


def test_contingency_flags_significance_reversal():
    result = contingency([[20, 80], [18, 82]], published_p=0.001)
    assert result["preferred_p"] > 0.05
    assert result["status"] == "confirmed_discrepancy"


def test_contingency_does_not_compare_numerically_with_other_tests():
    result = contingency([[10, 20], [15, 25]], published_p=0.02, published_test="adjusted Z with clustering")
    assert result["status"] == "not_comparable"


# REC-06


def test_implied_count_with_rounding_range():
    result = implied_count(0.52, 166)
    assert result["nearest"] == 86
    assert result["status"] == "consistent"


def test_implied_count_from_frequency_and_denominator():
    result = implied_count(0.14, 2000)
    assert result["nearest"] == 280
    assert result["status"] == "consistent"


# REC-05


def test_count_unique_ignores_headers_and_empty_rows():
    rows = [{"gene": "TP53"}, {"gene": "TP53"}, {"gene": "EGFR"}, {"gene": ""}, {"gene": "gene"}]
    result = count_unique(rows, "gene", exclude_values=["gene"])
    assert result["unique"] == 2
    assert result["duplicated_keys"] == ["TP53"]


# REC-03


def test_summary_stats_matches_published_mean():
    result = summary_stats([33.0, 33.2, 33.4], published=33.2)
    assert result["status"] == "consistent"
    assert result["matched"] == "mean"


def test_summary_stats_censored_is_not_comparable():
    result = summary_stats([3.0, 4.0, 10.0], published=3.8, censored=True)
    assert result["status"] == "not_comparable"
    assert "Kaplan-Meier" in result["reason"]


# DEN-01


def test_denominators_subset_is_explained():
    result = reconcile_denominators([{"n": 22, "context": "a"}, {"n": 83, "context": "b"}, {"n": 105, "context": "total"}])
    assert result["classification"] == "different_populations"
    assert any("suma de partes" in relation for relation in result["relations"])


def test_denominators_unexplained_is_insufficient():
    result = reconcile_denominators([{"n": 47, "context": "qc table"}, {"n": 48, "context": "methods"}])
    assert result["classification"] == "insufficient_info"


# DEN-03


def test_exactly_vs_at_least_ambiguous_definition():
    counts = [2] * 27 + [1] * 8 + [0] * 65
    result = exactly_vs_at_least(counts, 2, published_pct=47.0)
    assert result["matches"] == []
    assert result["status"] == "not_comparable"


# REC-07


def test_median_stratum_differs_from_pooled_rate():
    result = median_stratum_vs_global([(20, 100), (50, 100), (80, 100)])
    assert result["median_of_strata"] == 50.0
    assert result["pooled"] == 50.0
    result = median_stratum_vs_global([(10, 100), (20, 100), (90, 20)])
    assert result["differ"] is True
    assert result["status"] == "not_comparable"


# REC-04


def test_classification_metrics_from_per_sample_rows():
    rows = [
        ("cancer", "cancer"), ("cancer", "cancer"), ("cancer", "healthy"),
        ("healthy", "healthy"), ("healthy", "cancer"), ("healthy", "healthy"),
    ]
    result = classification_metrics(rows, "cancer")
    assert result["sensitivity"] == round(2 / 3, 4)
    assert result["specificity"] == round(2 / 3, 4)
    assert result["accuracy"] == round(4 / 6, 4)


# DTA-01


def test_data_object_with_fewer_records_is_not_error():
    result = compare_object_to_text({"amplification": 82, "deletion": 45}, {"amplification": 147, "deletion": 134})
    assert result["status"] == "not_comparable"
    assert "derivado" in result["reason"]


def test_data_object_without_filter_is_discrepancy():
    result = compare_object_to_text({"genes": 20671}, {"genes": 20661})
    assert result["status"] == "confirmed_discrepancy"


# DTA-02


def test_label_order_consistency_detects_reversed_file():
    derived = [1.0, 2.0, 3.0, 4.0]
    printed = ["a", "b", "c", "d"]
    result = label_order_consistency(derived, printed)
    assert result["follows"] == "printed"
    reversed_values = [4.0, 3.0, 2.0, 1.0]
    result = label_order_consistency(reversed_values, printed)
    assert result["follows"] == "reversed"


# Base


def test_table_shape_classifier():
    assert classify_table_shape(["label", "prediction"], [["a", "a"], ["b", "a"]]) == "per_sample"
    assert classify_table_shape(["frequency", "share"], [["0.2", "0.5"], ["0.3", "0.5"]]) == "frequencies"
    assert classify_table_shape(["gene", "score"], [["A", "1"], ["B", "2"]]) in {"group_counts", "unknown"}


def test_number_extraction_keeps_context():
    numbers = extract_numbers_with_context("Sensitivity was 70% in the validation cohort.")
    assert numbers[0]["token"] == "70%"
    assert "sensitivity" in numbers[0]["context"].lower()
