"""Ingest preconditions, working-size normalisation, and crops."""

from __future__ import annotations

import pytest
from PIL import Image

from floorplan_analysis import config
from floorplan_analysis.ingest import (
    IngestRejection,
    check_preconditions,
    crop_region,
    ingest,
    sha256_bytes,
)
from floorplan_analysis.schemas import BBox


def _write(tmp_path, size, name="plan.jpg"):
    path = tmp_path / name
    Image.new("RGB", size, "white").save(path, format="JPEG")
    return path


def codes(findings):
    return {f.code for f in findings}


def test_low_resolution_is_rejected():
    findings = check_preconditions(900, 700)
    assert "resolution_too_low" in codes(findings)
    assert any(f.severity == "reject" for f in findings)


def test_marginal_resolution_warns_but_does_not_reject():
    findings = check_preconditions(1500, 1100)
    assert "resolution_marginal" in codes(findings)
    assert all(f.severity == "warn" for f in findings)


def test_ample_resolution_is_clean():
    assert check_preconditions(2400, 1800) == []


def test_extreme_aspect_ratio_warns():
    findings = check_preconditions(5000, 1000)
    assert "aspect_ratio_extreme" in codes(findings)
    assert all(f.severity == "warn" for f in findings)


def test_boundaries_are_inclusive_as_specified():
    # 1200 is the floor: at exactly 1200 it warns rather than rejects.
    assert "resolution_too_low" not in codes(check_preconditions(1200, 900))
    assert "resolution_marginal" in codes(check_preconditions(1200, 900))
    # 2000 and above is clean.
    assert check_preconditions(2000, 1500) == []


def test_ingest_rejects_a_small_image_before_any_model_call(tmp_path):
    path = _write(tmp_path, (800, 600))
    with pytest.raises(IngestRejection) as excinfo:
        ingest(path)
    assert "too low-resolution" in str(excinfo.value)


def test_ingest_hashes_the_original_bytes(tmp_path):
    path = _write(tmp_path, (2400, 1800))
    result = ingest(path)
    assert result.sha256 == sha256_bytes(path.read_bytes())
    assert len(result.sha256) == 64


def test_working_image_is_capped_at_the_vision_ceiling(tmp_path):
    path = _write(tmp_path, (5000, 2500))
    result = ingest(path)
    assert max(result.image.size) == config.MAX_LONG_EDGE_PX
    assert result.meta.original_width == 5000
    assert result.meta.working_width == config.MAX_LONG_EDGE_PX


def test_smaller_images_are_not_upscaled(tmp_path):
    """Upscaling adds no information, so it is not done."""
    path = _write(tmp_path, (1600, 1200))
    result = ingest(path)
    assert result.image.size == (1600, 1200)


def test_crop_is_upscaled_for_legibility():
    image = Image.new("RGB", (2000, 1500), "white")
    crop = crop_region(image, BBox(x0=0.1, y0=0.1, x1=0.3, y1=0.3), scale=2.0, pad=0.0)
    assert crop is not None
    # 20% of 2000 = 400px wide natively, doubled.
    assert max(crop.size) == 800


def test_crop_padding_adds_surrounding_context():
    image = Image.new("RGB", (1000, 1000), "white")
    tight = crop_region(image, BBox(x0=0.4, y0=0.4, x1=0.5, y1=0.5), scale=1.0, pad=0.0)
    padded = crop_region(image, BBox(x0=0.4, y0=0.4, x1=0.5, y1=0.5), scale=1.0, pad=0.05)
    assert padded.size > tight.size


def test_degenerate_bbox_returns_none_rather_than_raising():
    """One bad box must not abort the refinement of every other room."""
    image = Image.new("RGB", (2000, 1500), "white")
    assert crop_region(image, BBox(x0=0.5, y0=0.5, x1=0.5, y1=0.5)) is None
    assert crop_region(image, BBox(x0=0.8, y0=0.8, x1=0.2, y1=0.2)) is None


def test_crop_is_clamped_to_image_bounds():
    image = Image.new("RGB", (1000, 1000), "white")
    crop = crop_region(image, BBox(x0=0.0, y0=0.0, x1=1.0, y1=1.0), scale=1.0, pad=0.1)
    assert crop.size == (1000, 1000)
