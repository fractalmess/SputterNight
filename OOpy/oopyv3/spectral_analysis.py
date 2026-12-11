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
    n = len(I)
    if n < 10:
        return np.array([]), np.array([])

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
    window = max(10, n // 20)
    edge_guard = smooth_window

    peaks, valleys = [], []
    for i in range(edge_guard, n - edge_guard):
        if Is[i] > Is[i - 1] and Is[i] >= Is[i + 1]:
            lo, hi = max(0, i - window), min(n, i + window)
            base = min(Is[lo:i].min(), Is[i:hi].min())
            if Is[i] - base >= min_prom:
                peaks.append(i)
        if Is[i] < Is[i - 1] and Is[i] <= Is[i + 1]:
            lo, hi = max(0, i - window), min(n, i + window)
            top = max(Is[lo:i].max(), Is[i:hi].max())
            if top - Is[i] >= min_prom:
                valleys.append(i)

    def dedup(idxs, min_sep):
        out = []
        for idx in idxs:
            if not out or idx - out[-1] > min_sep:
                out.append(idx)
        return out

    peaks = dedup(peaks, smooth_window)
    valleys = dedup(valleys, smooth_window)
    return wl[peaks], wl[valleys]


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
