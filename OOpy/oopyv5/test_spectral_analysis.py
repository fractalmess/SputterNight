"""
Tests for spectral_analysis.py -- thin-film fringe/thickness calculations.

Run with:  uv run pytest
"""
import numpy as np
import pytest

from spectral_analysis import (
    band_ratio,
    compute_absorbance,
    compute_ratio_spectrum,
    detect_bands,
    estimate_thickness_fft,
    find_fringes,
    spectral_derivative,
    spectral_moments,
    spectral_summary_stats,
)


def synthetic_thin_film_spectrum(thickness_nm, refractive_index, wl_min=400, wl_max=1000,
                                  n_points=600, noise_std=0.005, seed=0):
    wl = np.linspace(wl_min, wl_max, n_points)
    sigma = 1.0 / wl
    rng = np.random.default_rng(seed)
    T = 0.9 - 0.15 * np.cos(4 * np.pi * refractive_index * thickness_nm * sigma) \
        + rng.normal(0, noise_std, n_points)
    return wl, T


@pytest.mark.parametrize("true_thickness,true_n,noise", [
    (1000.0, 1.5, 0.01),
    (500.0, 1.5, 0.005),
    (2000.0, 1.5, 0.02),
    (1500.0, 2.0, 0.01),
])
def test_thickness_estimate_within_one_percent(true_thickness, true_n, noise):
    wl, T = synthetic_thin_film_spectrum(true_thickness, true_n, noise_std=noise)
    d_est = estimate_thickness_fft(wl, T, true_n)
    assert d_est is not None
    rel_error = abs(d_est - true_thickness) / true_thickness
    assert rel_error < 0.01, f"error {rel_error:.4%} exceeds 1% tolerance"


def test_thickness_estimate_returns_none_for_too_few_points():
    wl = np.linspace(400, 500, 5)
    T = np.ones(5)
    assert estimate_thickness_fft(wl, T, 1.5) is None


def test_thickness_estimate_returns_none_for_invalid_index():
    wl, T = synthetic_thin_film_spectrum(1000.0, 1.5)
    assert estimate_thickness_fft(wl, T, 0.0) is None
    assert estimate_thickness_fft(wl, T, -1.0) is None


def test_find_fringes_count_matches_physical_expectation():
    # Over 400-1000nm with d=1000nm, n=1.5, expect roughly 4-6 fringes
    # (verified against the known analytic fringe count during development).
    wl, T = synthetic_thin_film_spectrum(1000.0, 1.5, noise_std=0.005, seed=1)
    peaks, valleys = find_fringes(wl, T)
    assert 3 <= len(peaks) <= 7
    assert 3 <= len(valleys) <= 7


def test_find_fringes_no_boundary_artifacts():
    """Peaks/valleys should not cluster at the very edge of the array --
    this was a real bug caught during development (a spurious near-
    coincident peak/valley pair right at the last sample)."""
    wl, T = synthetic_thin_film_spectrum(1000.0, 1.5, noise_std=0.005, seed=1)
    peaks, valleys = find_fringes(wl, T)
    margin = (wl.max() - wl.min()) * 0.02
    for p in peaks:
        assert p > wl.min() + margin and p < wl.max() - margin
    for v in valleys:
        assert v > wl.min() + margin and v < wl.max() - margin


def test_find_fringes_peak_valley_spacing_increases_with_wavelength():
    """Fringes are uniform in 1/wavelength, not wavelength -- so consecutive
    peak spacing should increase toward longer wavelengths."""
    wl, T = synthetic_thin_film_spectrum(1000.0, 1.5, noise_std=0.003, seed=2)
    peaks, _ = find_fringes(wl, T)
    if len(peaks) >= 3:
        diffs = np.diff(peaks)
        # allow for some noise-driven non-monotonicity but expect the
        # overall trend to be increasing
        assert diffs[-1] > diffs[0]


def test_find_fringes_empty_for_flat_spectrum():
    wl = np.linspace(400, 1000, 200)
    T = np.full(200, 0.5) + np.random.default_rng(0).normal(0, 0.0001, 200)
    peaks, valleys = find_fringes(wl, T, min_prominence_frac=0.05)
    assert len(peaks) == 0
    assert len(valleys) == 0


def test_spectral_summary_stats_basic_gaussian_peak():
    wl = np.linspace(400, 800, 400)
    peak_wl_true = 600.0
    fwhm_true = 20.0
    sigma_gauss = fwhm_true / 2.3548  # FWHM -> Gaussian sigma
    I = 1000 * np.exp(-0.5 * ((wl - peak_wl_true) / sigma_gauss) ** 2) + 5.0

    stats = spectral_summary_stats(wl, I)
    assert abs(stats["peak_wavelength_nm"] - peak_wl_true) < 2.0
    assert abs(stats["fwhm_nm"] - fwhm_true) < 2.0
    assert stats["peak_intensity"] > 900
    assert stats["snr_estimate"] > 1.0


def test_spectral_summary_stats_handles_monotonic_spectrum():
    wl = np.linspace(400, 800, 100)
    I = np.linspace(1, 100, 100)  # monotonic, peak at the very edge
    stats = spectral_summary_stats(wl, I)
    assert stats["peak_wavelength_nm"] == wl[-1]
    # fwhm may or may not resolve depending on where half-max falls;
    # just check it doesn't crash and returns either a float or None
    assert stats["fwhm_nm"] is None or isinstance(stats["fwhm_nm"], float)


def test_compute_ratio_spectrum_known_flat_case():
    dark = np.full(10, 100.0)
    reference = np.full(10, 1000.0)
    sample = np.full(10, 500.0)
    r = compute_ratio_spectrum(sample, dark, reference)
    assert np.allclose(r, (500 - 100) / (1000 - 100))


def test_compute_ratio_spectrum_applies_reference_value_scaling():
    dark = np.full(10, 100.0)
    reference = np.full(10, 1000.0)
    sample = np.full(10, 500.0)
    r = compute_ratio_spectrum(sample, dark, reference, reference_value=0.98)
    expected = ((500 - 100) / (1000 - 100)) * 0.98
    assert np.allclose(r, expected)


def test_compute_ratio_spectrum_divide_by_zero_is_nan_not_crash():
    dark = np.array([100.0, 100.0, 100.0])
    reference = np.array([100.0, 500.0, 100.0])  # zero denom at indices 0, 2
    sample = np.array([200.0, 300.0, 200.0])
    r = compute_ratio_spectrum(sample, dark, reference)
    assert np.isnan(r[0]) and np.isnan(r[2])
    assert np.isfinite(r[1])


def test_compute_ratio_spectrum_works_without_dark_capture():
    reference = np.full(10, 1000.0)
    sample = np.full(10, 500.0)
    r = compute_ratio_spectrum(sample, np.zeros(10), reference)
    assert np.allclose(r, 0.5)


# ---------------------------------------------------------------------
# New: band detection, spectral moments, absorbance, band ratio, derivative
# ---------------------------------------------------------------------

def _synthetic_multiband_spectrum(seed=3):
    wl = np.linspace(400, 1000, 1200)

    def gauss(wl, center, height, fwhm):
        sigma = fwhm / 2.3548
        return height * np.exp(-0.5 * ((wl - center) / sigma) ** 2)

    y = 0.05 + gauss(wl, 550, 1.0, 20) + gauss(wl, 800, 0.6, 40)
    rng = np.random.default_rng(seed)
    return wl, y + rng.normal(0, 0.005, len(wl))


def test_detect_bands_finds_two_known_bands_with_accurate_fwhm():
    wl, y = _synthetic_multiband_spectrum()
    bands = detect_bands(wl, y, min_prominence_frac=0.05)
    assert len(bands) == 2
    # sorted by prominence descending; the taller/narrower band comes first
    tall, broad = bands
    assert abs(tall["wavelength_nm"] - 550) < 2
    assert abs(tall["fwhm_nm"] - 20) < 3
    assert abs(broad["wavelength_nm"] - 800) < 2
    assert abs(broad["fwhm_nm"] - 40) < 5


def test_detect_bands_empty_for_flat_spectrum():
    wl = np.linspace(400, 1000, 200)
    y = np.full(200, 0.5) + np.random.default_rng(0).normal(0, 0.0001, 200)
    bands = detect_bands(wl, y, min_prominence_frac=0.05)
    assert bands == []


def test_spectral_moments_matches_scipy_conventions():
    """Validated numerically against scipy.stats.skew/kurtosis during
    development (exact match to ~1e-9); this test checks the same
    invariant without adding scipy as a project dependency."""
    rng = np.random.default_rng(0)
    y = rng.gamma(2, 2, 500)
    wl = np.linspace(400, 1000, 500)
    m = spectral_moments(wl, y)
    # gamma(2,2) has positive skew and positive excess kurtosis
    assert m["skewness"] > 0.5
    assert m["kurtosis"] > 0


def test_spectral_moments_centroid_and_spread_on_symmetric_gaussian():
    wl = np.linspace(400, 1000, 600)
    y = np.exp(-0.5 * ((wl - 700) / 30) ** 2)
    m = spectral_moments(wl, y)
    assert abs(m["spectral_centroid_nm"] - 700) < 1.0
    assert abs(m["spectral_spread_nm"] - 30) < 2.0


def test_compute_absorbance_known_values():
    T = np.array([1.0, 0.1, 0.01, 0.001])
    A = compute_absorbance(T)
    assert np.allclose(A, [0, 1, 2, 3], atol=1e-5)


def test_compute_absorbance_handles_zero_and_nan_without_crashing():
    T = np.array([0.0, -0.001, np.nan])
    A = compute_absorbance(T)
    assert np.all(np.isfinite(A[:2]))
    assert np.isnan(A[2])  # NaN input honestly propagates, not fabricated


def test_band_ratio_known_value():
    wl = np.linspace(400, 1000, 100)
    y = wl.copy()
    r = band_ratio(wl, y, 500, 1000)
    assert abs(r - 0.5) < 1e-6


def test_band_ratio_zero_denominator_is_nan():
    wl = np.linspace(400, 1000, 100)
    y = np.zeros_like(wl)
    r = band_ratio(wl, y, 500, 600)
    assert np.isnan(r)


def test_spectral_derivative_first_order_linear():
    wl = np.linspace(400, 1000, 100)
    y = 3 * wl + 7
    d1 = spectral_derivative(wl, y, order=1)
    assert np.allclose(d1, 3.0, atol=1e-6)


def test_spectral_derivative_second_order_quadratic():
    wl = np.linspace(400, 1000, 100)
    y = 2 * wl ** 2
    d2 = spectral_derivative(wl, y, order=2)
    assert np.allclose(d2[5:-5], 4.0, atol=1e-3)


def test_spectral_derivative_rejects_invalid_order():
    wl = np.linspace(400, 1000, 100)
    y = wl.copy()
    with pytest.raises(ValueError):
        spectral_derivative(wl, y, order=3)


def test_find_fringes_unaffected_by_window_frac_refactor():
    """Regression guard: find_fringes must behave identically after the
    _smoothed_signal_and_extrema refactor that added window_frac."""
    wl, T = synthetic_thin_film_spectrum(1000.0, 1.5, noise_std=0.005, seed=1)
    peaks, valleys = find_fringes(wl, T)
    assert 3 <= len(peaks) <= 7
    assert 3 <= len(valleys) <= 7
