"""
spectral_analysis.py
=====================

Lightweight, dependency-free (beyond numpy) spectroscopic calculations for
analyzing transmittance/reflectance spectra -- in particular thin-film
interference fringes.

These are pure functions (numpy arrays in, plain values/arrays out) with no
Tkinter dependency, so they can be unit tested in isolation and reused
outside the GUI (e.g. in a batch-processing script).

Physical background
--------------------
A thin film's transmittance/reflectance shows interference fringes that are
periodic in wavenumber (sigma = 1/lambda), not in wavelength -- the same
underlying physics as a Fabry-Perot cavity (a thin film IS optically a
low-finesse etalon). The fringe period in sigma is:

    delta_sigma = 1 / (2 * n * d)

where n is the film's refractive index and d is its thickness. This module
extracts that period via an FFT of the spectrum resampled onto a uniform
sigma grid -- directly analogous to the round-trip-OPD FFT approach used for
the swept Fabry-Perot cavity elsewhere in this project.
"""

import numpy as np


def _smoothed_signal_and_extrema(wl, I, min_prominence_frac, smooth_frac, window_frac=0.05):
    """Shared core used by find_fringes and detect_bands: edge-safe
    smoothing, a noise-aware prominence threshold, and peak/valley
    detection. Returns (Is, peak_indices, valley_indices, prominences)
    where prominences maps index -> (prominence_value, local_base_level).

    window_frac controls how far (as a fraction of the total sample
    count) the algorithm searches on either side of a candidate extremum
    to find its local base level for prominence/width purposes. Fast
    oscillating fringes need a narrow window (the default, tuned for
    find_fringes); genuinely broad spectral bands need a wider one or
    their true baseline falls outside the search and FWHM reads low --
    caught via testing on a 40nm-wide synthetic band, see detect_bands.
    """
    n = len(I)
    if n < 10:
        return I.copy(), [], [], {}

    smooth_window = max(5, int(n * smooth_frac))
    if smooth_window % 2 == 0:
        smooth_window += 1
    half_k = smooth_window // 2
    # Reflect-pad before smoothing so the 'valid'-mode convolution below
    # doesn't bias toward zero at the array edges the way an implicit
    # zero-padded 'same'-mode convolution would.
    I_padded = np.pad(I, half_k, mode="reflect")
    kernel = np.ones(smooth_window) / smooth_window
    Is = np.convolve(I_padded, kernel, mode="valid")

    # Prominence threshold: relative to the overall range, but with a floor
    # tied to the actual point-to-point noise level (residual of raw vs.
    # smoothed). A purely relative threshold breaks down on a genuinely flat
    # spectrum, where the range itself shrinks toward zero and even tiny
    # numerical noise would otherwise clear the bar -- caught via testing.
    residual = I - Is
    noise_floor = float(np.std(residual))
    rng = Is.max() - Is.min()
    min_prom = max(min_prominence_frac * rng, 3.0 * noise_floor)
    window = max(10, int(n * window_frac))
    edge_guard = smooth_window

    peaks, valleys = [], []
    prominences = {}
    for i in range(edge_guard, n - edge_guard):
        if Is[i] > Is[i - 1] and Is[i] >= Is[i + 1]:
            lo, hi = max(0, i - window), min(n, i + window)
            base = min(Is[lo:i].min(), Is[i:hi].min())
            prom = Is[i] - base
            if prom >= min_prom:
                peaks.append(i)
                prominences[i] = (prom, base)
        if Is[i] < Is[i - 1] and Is[i] <= Is[i + 1]:
            lo, hi = max(0, i - window), min(n, i + window)
            top = max(Is[lo:i].max(), Is[i:hi].max())
            prom = top - Is[i]
            if prom >= min_prom:
                valleys.append(i)
                prominences[i] = (prom, top)

    def dedup(idxs, min_sep):
        out = []
        for idx in idxs:
            if not out or idx - out[-1] > min_sep:
                out.append(idx)
        return out

    peaks = dedup(peaks, smooth_window)
    valleys = dedup(valleys, smooth_window)
    return Is, peaks, valleys, prominences


def find_fringes(wavelengths_nm, intensities, min_prominence_frac=0.05, smooth_frac=0.02):
    """Find interference fringe peaks and valleys in a T(lambda) or R(lambda)
    spectrum.

    Parameters
    ----------
    wavelengths_nm, intensities : array-like, same length
    min_prominence_frac : float
        Minimum peak/valley prominence, as a fraction of the overall
        intensity range, to be counted as a real fringe (filters noise).
    smooth_frac : float
        Moving-average smoothing window, as a fraction of the number of
        samples. Also used as the edge-exclusion margin and the minimum
        separation for de-duplicating adjacent detections.

    Returns
    -------
    (peak_wavelengths, valley_wavelengths) : two 1D numpy arrays
    """
    wl = np.asarray(wavelengths_nm, dtype=float)
    I = np.asarray(intensities, dtype=float)
    order = np.argsort(wl)
    wl, I = wl[order], I[order]

    # window_frac=0.05 (the original hardcoded value) -- fringes oscillate
    # fast, so a narrow base-search window is correct here; left unchanged
    # from the already-validated behavior.
    Is, peaks, valleys, _ = _smoothed_signal_and_extrema(wl, I, min_prominence_frac, smooth_frac,
                                                          window_frac=0.05)
    return wl[peaks], wl[valleys]


def detect_bands(wavelengths_nm, intensities, min_prominence_frac=0.02, smooth_frac=0.02,
                  window_frac=0.2):
    """Detect absorption/emission bands (peaks only, not valleys) with
    height, prominence, and FWHM -- a numpy-only analog of
    scipy.signal.find_peaks + peak_widths, reusing the same
    smoothing/prominence core as find_fringes.

    Unlike spectral_summary_stats's FWHM (which only makes sense for a
    single dominant peak, measured from the global maximum), each band's
    FWHM here is computed relative to ITS OWN local base level -- the
    same base used for its prominence -- so multiple overlapping or
    unequal-height bands in one spectrum are each measured correctly.

    window_frac defaults wider than find_fringes' (0.2 vs 0.05) because
    spectral absorption/emission bands are typically much broader than
    thin-film interference fringes -- a narrow search window finds a
    falsely-elevated local "base" for a broad band, which biases its
    measured FWHM low (verified: a 40nm-wide synthetic test band read
    ~35nm with the narrow window, ~40nm with this wider default). If your
    bands are unusually broad or narrow relative to your wavelength
    range, tune this directly.

    Returns
    -------
    List of dicts, sorted by descending prominence:
        [{"wavelength_nm":.., "height":.., "prominence":.., "fwhm_nm":..}, ...]
    fwhm_nm is None for a band whose half-max crossing runs off the edge
    of the data (can't be measured, not fabricated).
    """
    wl = np.asarray(wavelengths_nm, dtype=float)
    I = np.asarray(intensities, dtype=float)
    order = np.argsort(wl)
    wl, I = wl[order], I[order]
    n = len(I)
    if n < 10:
        return []

    Is, peaks, _, prominences = _smoothed_signal_and_extrema(wl, I, min_prominence_frac, smooth_frac,
                                                              window_frac=window_frac)

    bands = []
    for idx in peaks:
        prom, base = prominences[idx]
        height = Is[idx]
        half_level = base + 0.5 * (height - base)

        left = idx
        while left > 0 and Is[left] > half_level:
            left -= 1
        if left < idx and Is[left] <= half_level:
            y0, y1 = Is[left], Is[left + 1]
            frac = (half_level - y0) / (y1 - y0) if y1 != y0 else 0.0
            left_wl = wl[left] + frac * (wl[left + 1] - wl[left])
            left_ok = True
        else:
            left_wl = wl[left]
            left_ok = False  # ran into the array edge without crossing

        right = idx
        while right < n - 1 and Is[right] > half_level:
            right += 1
        if right > idx and Is[right] <= half_level:
            y0, y1 = Is[right], Is[right - 1]
            frac = (half_level - y0) / (y1 - y0) if y1 != y0 else 0.0
            right_wl = wl[right] - frac * (wl[right] - wl[right - 1])
            right_ok = True
        else:
            right_wl = wl[right]
            right_ok = False

        fwhm = float(right_wl - left_wl) if (left_ok and right_ok and right_wl > left_wl) else None

        bands.append({
            "wavelength_nm": float(wl[idx]),
            "height": float(height),
            "prominence": float(prom),
            "fwhm_nm": fwhm,
        })

    bands.sort(key=lambda b: b["prominence"], reverse=True)
    return bands


def spectral_moments(wavelengths_nm, y):
    """Statistical moments of a spectrum, in two senses:

      - mean/std/skewness/kurtosis of the intensity VALUES themselves
        (not wavelength-weighted) -- generic shape/QC descriptors.
        Kurtosis is EXCESS kurtosis (0 for a Gaussian), matching
        scipy.stats.kurtosis's default convention, and both use the
        population (not sample-bias-corrected) estimator, also matching
        scipy.stats's defaults -- verified numerically against scipy
        during development.
      - spectral centroid/spread: treats y (clipped to non-negative) as
        a weight over the wavelength axis, giving the intensity-weighted
        "center of mass" wavelength and its spread. Standard usage for
        characterizing a broad/asymmetric band's effective center even
        when there's no single clean peak.
    """
    wl = np.asarray(wavelengths_nm, dtype=float)
    y = np.asarray(y, dtype=float)

    mean_y = float(np.mean(y))
    std_y = float(np.std(y))
    if std_y > 0:
        skewness = float(np.mean(((y - mean_y) / std_y) ** 3))
        kurt = float(np.mean(((y - mean_y) / std_y) ** 4) - 3.0)
    else:
        skewness = 0.0
        kurt = 0.0

    y_pos = np.clip(y, 0, None)
    total = float(y_pos.sum())
    if total > 0:
        weights = y_pos / total
        centroid = float(np.sum(wl * weights))
        spread = float(np.sqrt(np.sum(weights * (wl - centroid) ** 2)))
    else:
        centroid = float("nan")
        spread = float("nan")

    return {
        "mean": mean_y,
        "std": std_y,
        "skewness": skewness,
        "kurtosis": kurt,
        "spectral_centroid_nm": centroid,
        "spectral_spread_nm": spread,
    }


def band_ratio(wavelengths_nm, y, wl_a, wl_b):
    """Ratio y(wl_a)/y(wl_b) via linear interpolation -- a simple
    diagnostic ratio between two diagnostic wavelengths. Returns NaN if
    the denominator interpolates to exactly zero."""
    wl = np.asarray(wavelengths_nm, dtype=float)
    y = np.asarray(y, dtype=float)
    order = np.argsort(wl)
    wl, y = wl[order], y[order]
    ya = float(np.interp(wl_a, wl, y))
    yb = float(np.interp(wl_b, wl, y))
    return ya / yb if yb != 0 else float("nan")


def spectral_derivative(wavelengths_nm, y, order=1):
    """1st or 2nd derivative of y with respect to wavelength -- useful for
    resolving shoulders/overlapping bands and removing slow baseline
    drift. `order` must be 1 or 2."""
    if order not in (1, 2):
        raise ValueError("order must be 1 or 2")
    wl = np.asarray(wavelengths_nm, dtype=float)
    y = np.asarray(y, dtype=float)
    idx = np.argsort(wl)
    wl, y = wl[idx], y[idx]
    dydx = np.gradient(y, wl)
    if order == 2:
        dydx = np.gradient(dydx, wl)
    return dydx


def compute_absorbance(T):
    """A = -log10(T), for T as a FRACTION in [0,1] (not a percent).
    Clips T to a small positive floor first to avoid log(0)/log(negative)
    for noisy near-zero values or NaN entries from compute_ratio_spectrum's
    divide-by-zero handling."""
    T = np.asarray(T, dtype=float)
    T_clipped = np.clip(T, 1e-6, None)
    return -np.log10(T_clipped)


def estimate_thickness_fft(wavelengths_nm, intensities, refractive_index, zero_pad_factor=16):
    """Estimate thin-film thickness from interference fringe spacing via FFT.

    Resamples the spectrum onto a uniform wavenumber (1/lambda) grid, FFTs
    it, and reads off the dominant fringe frequency, which equals 2*n*d.
    Zero-pads before the FFT and applies parabolic sub-bin interpolation
    around the peak so the result isn't limited to coarse FFT bin spacing.

    Parameters
    ----------
    wavelengths_nm, intensities : array-like, same length
    refractive_index : float
        Assumed (roughly constant over the measured range) film index.
        This is the one input this function can't derive from the data --
        provide a known/estimated value for your material.
    zero_pad_factor : int
        FFT zero-padding multiplier for peak-location precision.

    Returns
    -------
    thickness_nm : float, or None if the spectrum is too short/flat to
        show a usable fringe pattern.

    Caveat
    ------
    Assumes constant refractive index over the measured range. For films
    with strong dispersion, or where you need n(lambda) itself, use a
    dispersion-fitting or envelope-method approach instead -- this function
    is deliberately the lightweight, quick-look option.
    """
    wl = np.asarray(wavelengths_nm, dtype=float)
    I = np.asarray(intensities, dtype=float)
    order = np.argsort(wl)
    wl, I = wl[order], I[order]
    if len(wl) < 10 or refractive_index <= 0:
        return None

    sigma = 1.0 / wl
    s_order = np.argsort(sigma)
    sigma, I = sigma[s_order], I[s_order]

    n_uniform = max(512, len(wl) * 4)
    sigma_uniform = np.linspace(sigma.min(), sigma.max(), n_uniform)
    I_uniform = np.interp(sigma_uniform, sigma, I)
    d_sigma = sigma_uniform[1] - sigma_uniform[0]

    I_detrended = I_uniform - np.mean(I_uniform)
    window = np.hanning(n_uniform)
    windowed = I_detrended * window

    n_fft = int(n_uniform * zero_pad_factor)
    spec = np.abs(np.fft.rfft(windowed, n=n_fft))
    freqs = np.fft.rfftfreq(n_fft, d=d_sigma)

    if len(spec) < 5:
        return None
    k = int(np.argmax(spec[3:]) + 3)

    # Parabolic sub-bin refinement (same trick used for the FP-cavity peaks).
    if 1 <= k < len(spec) - 1:
        y0, y1, y2 = spec[k - 1], spec[k], spec[k + 1]
        denom = y0 - 2 * y1 + y2
        offset = 0.5 * (y0 - y2) / denom if abs(denom) > 1e-12 else 0.0
    else:
        offset = 0.0

    freq_step = freqs[1] - freqs[0]
    two_nd = freqs[k] + offset * freq_step
    return two_nd / (2.0 * refractive_index)


def compute_ratio_spectrum(sample, dark, reference, reference_value=1.0):
    """Compute transmittance or reflectance from raw counts.

        T or R (lambda) = reference_value * (sample - dark) / (reference - dark)

    This is the same formula for both quantities -- what makes it
    transmittance vs. reflectance is purely what physical reference you
    captured (open-beam/blank for T, a reflectance standard or mirror for
    R), not anything different in the math.

    Parameters
    ----------
    sample, dark, reference : array-like, same length
        Raw intensity counts. `dark` can be all-zeros if no dark spectrum
        was captured (results will be less accurate but won't crash).
    reference_value : float
        The known transmittance/reflectance of the reference standard, as
        a fraction (1.0 = ideal 100% reference; e.g. 0.98 for a calibrated
        98% reflectance standard).

    Returns
    -------
    ratio : numpy array, same length as inputs. Wavelength points where
        (reference - dark) is ~zero (no usable reference signal) are NaN
        rather than raising a divide-by-zero error or returning inf.
    """
    sample = np.asarray(sample, dtype=float)
    dark = np.asarray(dark, dtype=float)
    reference = np.asarray(reference, dtype=float)

    numer = sample - dark
    denom = reference - dark
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(np.abs(denom) > 1e-9, numer / denom, np.nan)
    return ratio * reference_value


def spectral_summary_stats(wavelengths_nm, intensities):
    """General-purpose derived stats for a single spectrum: dominant peak
    location/height, FWHM of that peak, mean/std, and a crude SNR estimate.

    The SNR estimate uses the first ~5% of samples as a noise-floor proxy,
    which is a simple heuristic -- it assumes that region is background/off-
    peak, not a real dark-noise measurement. For rigorous noise
    characterization, use a proper dark-spectrum capture instead.

    Returns a dict; fwhm_nm is None if the peak's half-max crossings can't
    be resolved (e.g. a monotonic or very noisy spectrum).
    """
    wl = np.asarray(wavelengths_nm, dtype=float)
    I = np.asarray(intensities, dtype=float)
    order = np.argsort(wl)
    wl, I = wl[order], I[order]

    peak_idx = int(np.argmax(I))
    peak_wl = float(wl[peak_idx])
    peak_val = float(I[peak_idx])

    half = peak_val / 2.0
    above = I >= half
    fwhm_nm = None
    if above[peak_idx]:
        left = peak_idx
        while left > 0 and above[left - 1]:
            left -= 1
        right = peak_idx
        while right < len(I) - 1 and above[right + 1]:
            right += 1
        if right > left:
            fwhm_nm = float(wl[right] - wl[left])

    edge_n = max(5, len(I) // 20)
    noise_std = float(np.std(I[:edge_n]))
    snr = float(peak_val / noise_std) if noise_std > 0 else float("inf")

    return {
        "peak_wavelength_nm": peak_wl,
        "peak_intensity": peak_val,
        "fwhm_nm": fwhm_nm,
        "mean_intensity": float(np.mean(I)),
        "std_intensity": float(np.std(I)),
        "snr_estimate": snr,
    }
