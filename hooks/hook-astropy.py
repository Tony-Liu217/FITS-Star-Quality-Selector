# This application only reads FITS images. The generic contributed hook imports
# every Astropy subpackage, including optional plotting/testing dependencies.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

hiddenimports = collect_submodules('astropy.io.fits', filter=lambda name: '.tests' not in name)
hiddenimports += ['numpy.lib.recfunctions']
datas = collect_data_files('astropy', includes=['*.cfg', 'CITATION', 'io/fits/*.txt'])
datas += copy_metadata('astropy') + copy_metadata('numpy')
excludedimports = ['astropy.visualization']
