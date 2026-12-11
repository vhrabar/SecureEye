# Download the dlib data files and the ONNX models the pipelines need

import dlib_models
import onnx_models

from cli.output import fail, ok, say
from i18n import _

dlib_directory = str(dlib_models.data_dir())
onnx_directory = str(onnx_models.models_dir())

dlib_fetched: list[str] = []
onnx_fetched: list[str] = []

if dlib_models.missing():
    say(_("Downloading the dlib data files to {}").format(dlib_directory))
    try:
        dlib_fetched = dlib_models.fetch(lambda name: say("  " + name))
    except (OSError, dlib_models.FetchError) as err:
        fail("fetch_failed", _("Could not download the dlib data files: {}").format(err))
else:
    say(_("The dlib data files are already in {}").format(dlib_directory))

if onnx_models.missing():
    say(_("Downloading the ONNX models to {}").format(onnx_directory))
    try:
        onnx_fetched = onnx_models.fetch(progress=lambda name: say("  " + name))
    except (OSError, onnx_models.FetchError) as err:
        fail("fetch_failed", _("Could not download the ONNX models: {}").format(err))
else:
    say(_("The ONNX models are already in {}").format(onnx_directory))

# "fetched" and "directory" stay the dlib files', as before the ONNX models were added.
ok(
    {
        "fetched": dlib_fetched,
        "directory": dlib_directory,
        "onnx": {"fetched": onnx_fetched, "directory": onnx_directory},
    },
    _("Done."),
)
