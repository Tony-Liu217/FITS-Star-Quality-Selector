from pathlib import Path
import hashlib
import json
import subprocess
import sys

import numpy as np
import pytest
from astropy.io import fits

from fits_quality import (Config, Measurement, _gaussian, _gaussian_jacobian, analyze_folder,
                          append_event, directory_lock, fingerprint, make_name, measure, read_image, undo_folder)


def star_field(sx=1.8, sy=None, theta=.37, cfa=False, seed=7):
    sy = sy or sx
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[:512, :512]
    signal = np.zeros(xx.shape, dtype=float)
    for y in (55, 155, 255, 355, 455):
        for x in (55, 155, 255, 355, 455):
            dx, dy = xx-(x+.23), yy-(y-.31)
            u, v = dx*np.cos(theta)+dy*np.sin(theta), -dx*np.sin(theta)+dy*np.cos(theta)
            signal += rng.uniform(500, 2500)*np.exp(-.5*((u/sx)**2+(v/sy)**2))
    if cfa:
        signal[0::2, 0::2] *= 3
        signal[1::2, 1::2] *= .2
    return (signal + 100 + xx*.015 + yy*.01 + rng.normal(0, 2, signal.shape)).astype('f4')


def save(path, data, **header):
    fits.PrimaryHDU(data, fits.Header(header)).writeto(path)
    return path


def test_gaussian_jacobian_matches_central_differences():
    p = np.array([1.3, .24, -.37, 2.1, 1.3, -.45, .02, -.04, .09])
    y, x = np.mgrid[-5:6, -5:6].reshape(2, -1)
    step = 1e-6 * np.eye(len(p))
    numeric = np.column_stack([(_gaussian(p + delta, x, y) - _gaussian(p - delta, x, y)) / 2e-6
                               for delta in step])
    np.testing.assert_allclose(_gaussian_jacobian(p, x, y), numeric, rtol=1e-6, atol=1e-9)


@pytest.mark.parametrize('sx,sy', [(1.0, 1.0), (1.8, 1.8), (3., 3.), (5., 5.), (3.5, 1.2)])
def test_known_psf_width_and_elongation(tmp_path, sx, sy):
    p = save(tmp_path/'synthetic.fits', star_field(sx, sy))
    m = measure(p, Config(max_stars=40))
    assert m.status == 'OK', m
    assert m.fwhm == pytest.approx(2.354820045*np.sqrt(sx*sy), rel=.06)
    assert m.eccentricity == pytest.approx(np.sqrt(1-(min(sx,sy)/max(sx,sy))**2), abs=.12)


def test_cfa_fits_original_green_pixels(tmp_path):
    p = save(tmp_path/'彩色.fits', star_field(1.8, 1.3, cfa=True), BAYERPAT='RGGB')
    m = measure(p)
    assert m.status == 'OK', m
    assert m.mode == 'CFA-RGGB-G'
    assert m.fwhm == pytest.approx(2.35482*np.sqrt(1.8*1.3), rel=.06)


def test_hot_pixels_and_saturated_stars_do_not_win(tmp_path):
    data = star_field()
    rng = np.random.default_rng(10)
    for y, x in rng.integers(5, 507, (90, 2)):
        data[y, x] = 65000
    data[51:60, 51:60] = 65000
    m = measure(save(tmp_path/'hot.fits', data, SATURATE=60000))
    assert m.status == 'OK', m
    assert m.fwhm == pytest.approx(2.35482*1.8, rel=.08)


def test_blank_noise_and_corrupt_are_never_good(tmp_path):
    blank = save(tmp_path/'blank.fits', np.zeros((256, 256), dtype='f4'))
    noise = save(tmp_path/'noise.fits', np.random.default_rng(3).normal(100, 5, (256, 256)).astype('f4'))
    corrupt = tmp_path/'corrupt.fit'
    corrupt.write_text('not FITS')
    assert measure(blank).status == 'REVIEW'
    assert measure(noise).status == 'REVIEW'
    assert measure(corrupt).status == 'ERROR'
    assert 'F000.00' not in make_name(blank.name, measure(blank))


def test_reader_unsigned_extension_rgb_and_calibration(tmp_path):
    data = np.maximum(0, star_field()).astype('uint16')
    p = save(tmp_path/'uint16.FITS', data)
    raw, *_ = read_image(p, Config())
    assert np.array_equal(raw, data)
    assert measure(p).status == 'OK'
    ext = tmp_path/'extension.fits'
    fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(data)]).writeto(ext)
    assert measure(ext).status == 'OK'
    comp = tmp_path/'compressed.fits.fz'
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(data)]).writeto(comp)
    assert measure(comp).status == 'OK'
    rgb = save(tmp_path/'rgb.fits', np.stack([data]*3))
    assert measure(rgb).mode == 'RGB-G'
    flat = save(tmp_path/'flat.fits', data, IMAGETYP='Flat Frame')
    assert measure(flat).status == 'SKIP'
    cube = save(tmp_path/'cube.fits', np.stack([data]*5))
    assert measure(cube).status == 'ERROR'


def test_nan_background_and_scaled_data(tmp_path):
    data = star_field()
    data[:3, :3] = np.nan
    p = save(tmp_path/'nan.fits', data)
    assert measure(p).status == 'OK'
    data[:200] = np.nan
    assert measure(save(tmp_path/'invalid.fits', data)).status == 'ERROR'
    hdu = fits.PrimaryHDU(star_field())
    hdu.scale('int16', bscale=.1, bzero=100)
    hdu.writeto(tmp_path/'scaled.fits')
    assert measure(tmp_path/'scaled.fits').fwhm == pytest.approx(2.35482*1.8, rel=.06)


def test_rename_repeat_and_restore_preserve_every_byte(tmp_path):
    p = save(tmp_path/'中文 空格 [1].FiTs', star_field())
    digest = fingerprint(p)
    _, rows = analyze_folder(tmp_path, Config(max_stars=30), log=lambda _: None)
    renamed = tmp_path/rows[0]['current_name']
    assert rows[0]['action'] == 'renamed'
    assert not p.exists() and fingerprint(renamed) == digest
    _, again = analyze_folder(tmp_path, Config(max_stars=30), log=lambda _: None)
    assert again[0]['action'] == 'unchanged'
    assert again[0]['current_name'].count('FQ_') == 1
    assert undo_folder(tmp_path, log=lambda _: None) == (1, 0)
    assert p.exists() and fingerprint(p) == digest
    assert undo_folder(tmp_path, log=lambda _: None) == (0, 0)


def test_preview_is_readonly_and_nonrecursive(tmp_path):
    p = save(tmp_path/'a.fits', star_field())
    nested = tmp_path/'sub'
    nested.mkdir()
    save(nested/'nested.fits', star_field())
    digest = fingerprint(p)
    _, rows = analyze_folder(tmp_path, Config(), preview=True, log=lambda _: None)
    assert len(rows) == 1 and rows[0]['action'] == 'preview'
    assert p.exists() and fingerprint(p) == digest
    assert not (tmp_path/'.fits_quality_history.jsonl').exists()


def test_restore_collision_and_changed_file_are_safe(tmp_path):
    p = save(tmp_path/'original.fits', star_field())
    _, rows = analyze_folder(tmp_path, Config(), log=lambda _: None)
    renamed = tmp_path/rows[0]['current_name']
    p.write_bytes(b'user file')
    assert undo_folder(tmp_path, log=lambda _: None) == (0, 1)
    assert p.read_bytes() == b'user file'
    p.unlink()
    with renamed.open('ab') as f:
        f.write(b'changed')
    assert undo_folder(tmp_path, log=lambda _: None) == (0, 1)
    assert renamed.exists() and not p.exists()


def test_rename_collision_is_not_overwritten(tmp_path):
    p = save(tmp_path/'a.fits', star_field())
    target = tmp_path/make_name(p.name, measure(p))
    # Destination directory is not scanned as FITS, but must not be replaced.
    target.mkdir()
    _, rows = analyze_folder(tmp_path, Config(), log=lambda _: None)
    assert rows[0]['action'] == 'rename_failed'
    assert p.exists() and target.is_dir()


def test_lock_blocks_second_process_and_releases(tmp_path):
    code = ('from pathlib import Path; from fits_quality import directory_lock; '
            'with_lock = directory_lock(Path(__import__("sys").argv[1])); '
            'with_lock.__enter__()')
    with directory_lock(tmp_path):
        proc = subprocess.run([sys.executable, '-c', code, str(tmp_path)],
                              cwd=Path(__file__).parent, capture_output=True)
        assert proc.returncode != 0
    with directory_lock(tmp_path):
        pass


def test_recovery_after_incomplete_journal_and_path_injection(tmp_path):
    p = save(tmp_path/'a.fits', star_field())
    _, rows = analyze_folder(tmp_path, Config(), log=lambda _: None)
    journal = tmp_path/'.fits_quality_history.jsonl'
    with journal.open('a', encoding='utf-8') as f:
        f.write(json.dumps(dict(event='rename', target='../escape.fits', original='x.fits'))+'\n')
        f.write('{incomplete')
    assert undo_folder(tmp_path, log=lambda _: None) == (1, 1)
    assert p.exists()


def test_sortable_prefix_and_no_stacking():
    names = [make_name('a.fits', Measurement(status='OK', fwhm=f, eccentricity=.45, stars=200))
             for f in (2.1, 11.3, 5.7)]
    assert sorted(names) == [names[0], names[2], names[1]]
    assert make_name(names[0], Measurement(status='OK', fwhm=3.1, eccentricity=.3, stars=20)).endswith('__a.fits')


def test_new_run_after_torn_history_record(tmp_path):
    journal = tmp_path/'.fits_quality_history.jsonl'
    journal.write_bytes(b'{"event": "rena')
    p = save(tmp_path/'after_crash.fits', star_field())
    _, rows = analyze_folder(tmp_path, Config(), log=lambda _: None)
    assert rows[0]['action'] == 'renamed'
    assert undo_folder(tmp_path, log=lambda _: None) == (1, 0)
    assert p.exists()


def test_refit_changes_prefix_but_restores_original(tmp_path):
    p = save(tmp_path/'a.fits', star_field())
    _, first = analyze_folder(tmp_path, Config(max_stars=12), log=lambda _: None)
    _, second = analyze_folder(tmp_path, Config(max_stars=20), log=lambda _: None)
    assert first[0]['current_name'] != second[0]['current_name']
    assert second[0]['current_name'].count('FQ_') == 1
    assert undo_folder(tmp_path, log=lambda _: None) == (1, 0)
    assert p.exists()
